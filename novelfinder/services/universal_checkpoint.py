from __future__ import annotations
import uuid

import threading

from novelfinder.services.consistency_fabric import named_file_lock

import copy
import hashlib
import json
import logging
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any

VERSION = "0.9.11.4-r7.2.3.33+REV16"
ROOT = Path(__file__).resolve().parents[2]
STATE_ROOT = ROOT / "data" / "checkpoints"
LATEST = ROOT / "diagnostics" / "checkpoint_recovery_latest.json"
_MKDIR_CACHE: set[str] = set()
_LOGGER = logging.getLogger(__name__)
_MISSING = object()


class CheckpointCorruptError(RuntimeError):
    # Checkpoint ilegível que não pôde ser posto em quarentena com
    # segurança. É levantada em vez de seguir com estado vazio, para a
    # próxima escrita nunca sobrescrever o arquivo corrompido sem registro.
    def __init__(self, path: Path | str, message: str):
        super().__init__(message)
        self.path = Path(path)
        self.quarantine_path: Path | None = None


def _lock_name(path: Path) -> str:
    return "a1952:universal_checkpoint:" + str(path)


def _quarantine_corrupt(path: Path, reason: str) -> Path:
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S.%f")
    for counter in range(1000):
        suffix = f".corrupt-{stamp}-{os.getpid()}"
        if counter:
            suffix += f"-{counter}"
        candidate = path.with_name(path.name + suffix)
        if candidate.exists():
            continue
        try:
            # os.rename no Windows falha se o destino existir: quarentena
            # anterior nunca é sobrescrita.
            os.rename(path, candidate)
        except FileExistsError:
            continue
        _LOGGER.error(
            "checkpoint corrompido posto em quarentena: %s -> %s (%s)",
            path,
            candidate,
            reason,
        )
        return candidate
    raise OSError(f"sem nome livre para quarentena de {path}")


def _read_checkpoint(path: Path) -> tuple[dict[str, Any] | None, str, Path | None]:
    # Retorna (dados, status, quarentena); status é loaded, missing ou
    # corrupt_quarantined. Dados None significa começar do zero: arquivo
    # ausente ou corrompido já preservado em quarentena.
    if not path.is_file():
        return None, "missing", None
    reason: str | None = None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, "missing", None
    except UnicodeDecodeError as exc:
        reason = f"texto não é UTF-8 válido: {exc}"
    except json.JSONDecodeError as exc:
        reason = f"JSON inválido: {exc}"
    except OSError as exc:
        _LOGGER.error("checkpoint ilegível, sem sobrescrever: %s (%s)", path, exc)
        raise CheckpointCorruptError(
            path, f"checkpoint ilegível: {path}: {exc}"
        ) from exc
    else:
        if not isinstance(value, dict):
            reason = f"tipo inesperado no topo: {type(value).__name__}"
        elif "stages" in value and not isinstance(value["stages"], dict):
            reason = f"tipo inesperado em stages: {type(value['stages']).__name__}"
        elif isinstance(value.get("stages"), dict) and not all(
            isinstance(stage, dict) for stage in value["stages"].values()
        ):
            reason = "tipo inesperado em stages.*: esperado objeto por estágio"
        else:
            return value, "loaded", None
    try:
        quarantine_path = _quarantine_corrupt(path, reason or "corrompido")
    except FileNotFoundError as exc:
        if not path.exists():
            _LOGGER.warning(
                "checkpoint corrompido já removido por outro processo: %s (%s)",
                path,
                reason,
            )
            return None, "corrupt_quarantined", None
        raise CheckpointCorruptError(
            path, f"checkpoint corrompido sem quarentena: {path}: {reason}"
        ) from exc
    except OSError as exc:
        _LOGGER.error(
            "falha ao pôr checkpoint corrompido em quarentena, sem sobrescrever: %s (%s)",
            path,
            exc,
        )
        raise CheckpointCorruptError(
            path,
            f"checkpoint corrompido sem quarentena: {path}: {reason}; {exc}",
        ) from exc
    return None, "corrupt_quarantined", quarantine_path


def _merge_checkpoint(
    baseline: dict[str, Any], disk: dict[str, Any], memory: dict[str, Any]
) -> dict[str, Any]:
    # Merge de 3 vias contra lost update entre processos: o que este
    # processo mudou desde a leitura (memory vs baseline) vence; o resto
    # vem do disco, preservando estágios gravados por outro processo
    # depois da nossa leitura.
    merged: dict[str, Any] = {}
    for key in set(baseline) | set(disk) | set(memory):
        if key in ("updated_at", "stages"):
            continue
        source = (
            memory
            if memory.get(key, _MISSING) != baseline.get(key, _MISSING)
            else disk
        )
        if key in source:
            merged[key] = source[key]
    base_stages = baseline.get("stages") if isinstance(baseline.get("stages"), dict) else {}
    disk_stages = disk.get("stages") if isinstance(disk.get("stages"), dict) else {}
    memory_stages = memory.get("stages") if isinstance(memory.get("stages"), dict) else {}
    stages: dict[str, Any] = {}
    for key in set(base_stages) | set(disk_stages) | set(memory_stages):
        source = (
            memory_stages
            if memory_stages.get(key, _MISSING) != base_stages.get(key, _MISSING)
            else disk_stages
        )
        if key in source:
            stages[key] = source[key]
    merged["stages"] = stages
    return merged

def _write_atomic_unlocked(path: Path, data: dict[str, Any]) -> None:
    # Chamador já detém named_file_lock(_lock_name(path)).
    _aj_pd = str(path.parent)
    if _aj_pd not in _MKDIR_CACHE:
        path.parent.mkdir(parents=True, exist_ok=True)
        _MKDIR_CACHE.add(_aj_pd)
    tmp = (path).with_name((path).name + f".a1952.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    json.loads(tmp.read_text(encoding="utf-8"))
    os.replace(tmp, path)

def _atomic_json(path: Path, data: dict[str, Any]) -> None:
    with named_file_lock(
        _lock_name(path),
        timeout=12.0,
        fail_soft=False,
    ):
        _write_atomic_unlocked(path, data)

def file_identity(path: Path | str) -> str:
    p = Path(path)
    try:
        st = p.stat()
        raw = f"{p.resolve()}|{st.st_size}|{st.st_mtime_ns}"
    except OSError:
        raw = str(p)
    return hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()[:24]

class CheckpointLedger:
    def __init__(self, job_type: str, source: Path | str, *, variant: str = "") -> None:
        self.job_type = str(job_type).strip() or "job"
        self.source = str(source)
        self.variant = str(variant)
        key = hashlib.sha256(
            f"{self.job_type}|{file_identity(source)}|{self.variant}".encode("utf-8")
        ).hexdigest()[:28]
        self.path = STATE_ROOT / self.job_type / f"{key}.json"
        # load_status distingue "não existe" (missing) de "existia e estava
        # corrompido" (corrupt_quarantined, com corrupt_quarantine_path) e
        # de leitura normal (loaded), sem quebrar chamadores que esperam
        # dict em .data. Se a quarentena falhar, CheckpointCorruptError é
        # levantada e nada é sobrescrito.
        with named_file_lock(_lock_name(self.path), timeout=12.0, fail_soft=False):
            data, self.load_status, self.corrupt_quarantine_path = _read_checkpoint(
                self.path
            )
        if data is None:
            data = {
                "version": VERSION,
                "job_type": self.job_type,
                "source": self.source,
                "variant": self.variant,
                "created_at": time.time(),
                "updated_at": time.time(),
                "stages": {},
            }
            if self.load_status == "corrupt_quarantined":
                data["_corrupt_checkpoint_quarantined"] = {
                    "quarantine_path": (
                        str(self.corrupt_quarantine_path)
                        if self.corrupt_quarantine_path
                        else None
                    ),
                    "detected_at": time.time(),
                }
        self.data = data
        self._baseline = copy.deepcopy(data)
        self._recover_interrupted()

    def _recover_interrupted(self) -> None:
        changed = False
        now = time.time()
        for stage in (self.data.get("stages") or {}).values():
            if stage.get("status") == "running":
                stage["status"] = "interrupted"
                stage["interrupted_at"] = now
                changed = True
        if changed:
            self.save()

    def save(self) -> None:
        with named_file_lock(_lock_name(self.path), timeout=12.0, fail_soft=False):
            disk, status, quarantine_path = _read_checkpoint(self.path)
            if status == "corrupt_quarantined":
                self.load_status = status
                self.corrupt_quarantine_path = quarantine_path
                self.data["_corrupt_checkpoint_quarantined"] = {
                    "quarantine_path": (
                        str(quarantine_path) if quarantine_path else None
                    ),
                    "detected_at": time.time(),
                }
            merged = (
                dict(self.data)
                if disk is None
                else _merge_checkpoint(self._baseline, disk, self.data)
            )
            merged["updated_at"] = time.time()
            _write_atomic_unlocked(self.path, merged)
            self.data = merged
            self._baseline = copy.deepcopy(merged)

    def stage(self, name: str) -> dict[str, Any]:
        return dict((self.data.get("stages") or {}).get(name) or {})

    def reusable(self, name: str, artifacts: list[Path | str] | None = None) -> bool:
        state = self.stage(name)
        if state.get("status") != "complete":
            return False
        checks = artifacts or state.get("artifacts") or []
        for item in checks:
            try:
                if Path(item).stat().st_size <= 0:
                    return False
            except OSError:
                return False
        return True

    def start(self, name: str, **details: Any) -> None:
        stages = self.data.setdefault("stages", {})
        stages[name] = {
            **dict(stages.get(name) or {}),
            "status": "running",
            "started_at": time.time(),
            "details": details,
        }
        self.save()

    def complete(self, name: str, artifacts: list[Path | str] | None = None, **details: Any) -> None:
        stages = self.data.setdefault("stages", {})
        stages[name] = {
            **dict(stages.get(name) or {}),
            "status": "complete",
            "completed_at": time.time(),
            "artifacts": [str(x) for x in (artifacts or [])],
            "details": details,
        }
        self.save()

    def fail(self, name: str, error: BaseException | str) -> None:
        stages = self.data.setdefault("stages", {})
        stages[name] = {
            **dict(stages.get(name) or {}),
            "status": "failed",
            "failed_at": time.time(),
            "error": str(error)[-3000:],
        }
        self.save()

def recovery_inventory(root: Path | str = ROOT) -> dict[str, Any]:
    root = Path(root)
    items: list[dict[str, Any]] = []
    totals = {"complete": 0, "running": 0, "interrupted": 0, "failed": 0, "other": 0, "corrupt": 0}
    if STATE_ROOT.is_dir():
        for path in STATE_ROOT.rglob("*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    raise ValueError(f"tipo inesperado no topo: {type(data).__name__}")
                stages = data.get("stages") or {}
                if not isinstance(stages, dict):
                    raise ValueError(f"tipo inesperado em stages: {type(stages).__name__}")
            except Exception as exc:
                # Inventário é leitura diagnóstica: não move o arquivo, mas
                # registra e conta o corrompido em vez de escondê-lo. A
                # quarentena acontece na próxima abertura do ledger.
                _LOGGER.error("checkpoint corrompido no inventário: %s (%s)", path, exc)
                totals["corrupt"] += 1
                items.append({
                    "path": str(path),
                    "corrupt": True,
                    "error": str(exc)[:500],
                    "updated_at": None,
                    "stages": {},
                })
                continue
            statuses = [str(v.get("status") or "") for v in stages.values() if isinstance(v, dict)]
            for status in statuses:
                if status in totals:
                    totals[status] += 1
                else:
                    totals["other"] += 1
            items.append({
                "path": str(path),
                "job_type": data.get("job_type"),
                "source": data.get("source"),
                "updated_at": data.get("updated_at"),
                "stages": stages,
            })
    report = {
        "version": VERSION,
        "generated_at": time.time(),
        "totals": totals,
        "jobs": sorted(items, key=lambda x: float(x.get("updated_at") or 0), reverse=True)[:300],
        "policy": {
            "never_delete_completed_artifacts": True,
            "reuse_only_if_artifact_exists": True,
            "running_becomes_interrupted_after_restart": True,
            "atomic_json": True,
        },
    }
    _atomic_json(LATEST, report)
    return report
