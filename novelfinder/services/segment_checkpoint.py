from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from novelfinder.services.consistency_fabric import named_file_lock
from novelfinder.services.safe_io_policy import validated_json_write

VERSION = "1.1-foundation-2"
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
        elif "units" in value and not isinstance(value["units"], dict):
            reason = f"tipo inesperado em units: {type(value['units']).__name__}"
        elif isinstance(value.get("units"), dict) and not all(
            isinstance(unit, dict) for unit in value["units"].values()
        ):
            reason = "tipo inesperado em units.*: esperado objeto por unidade"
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
    # vem do disco, preservando unidades gravadas por outro processo
    # depois da nossa leitura e sem ressuscitar invalidações alheias.
    merged: dict[str, Any] = {}
    for key in set(baseline) | set(disk) | set(memory):
        if key in ("updated_at", "units"):
            continue
        source = (
            memory
            if memory.get(key, _MISSING) != baseline.get(key, _MISSING)
            else disk
        )
        if key in source:
            merged[key] = source[key]
    base_units = baseline.get("units") if isinstance(baseline.get("units"), dict) else {}
    disk_units = disk.get("units") if isinstance(disk.get("units"), dict) else {}
    memory_units = memory.get("units") if isinstance(memory.get("units"), dict) else {}
    units: dict[str, Any] = {}
    for key in set(base_units) | set(disk_units) | set(memory_units):
        source = (
            memory_units
            if memory_units.get(key, _MISSING) != base_units.get(key, _MISSING)
            else disk_units
        )
        if key in source:
            units[key] = source[key]
    merged["units"] = units
    return merged


def fp(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode()
    ).hexdigest()


class SegmentCheckpointStore:
    # load_status distingue "não existe" (missing) de "existia e estava
    # corrompido" (corrupt_quarantined, com corrupt_quarantine_path) e de
    # leitura normal (loaded), sem quebrar chamadores que esperam dict em
    # .data. Se a quarentena falhar, CheckpointCorruptError é levantada e
    # nada é sobrescrito.
    def __init__(self, path: Path | str):
        self.path = Path(path)
        with named_file_lock(self._lock_name(), timeout=12.0, fail_soft=False):
            data, self.load_status, self.corrupt_quarantine_path = _read_checkpoint(
                self.path
            )
        if data is None:
            data = {"version": VERSION, "units": {}, "updated_at": time.time()}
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

    def _lock_name(self) -> str:
        return "segment_checkpoint:" + str(self.path.resolve())

    def save(self) -> None:
        with named_file_lock(self._lock_name(), timeout=12.0, fail_soft=False):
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
            validated_json_write(self.path, merged, indent=None)
            self.data = merged
            self._baseline = copy.deepcopy(merged)

    def complete(
        self,
        stage: str,
        unit_id: str,
        input_value: Any,
        artifacts: Iterable[Path | str] = (),
        details: dict | None = None,
        *,
        persist: bool = True,
    ) -> None:
        self.data.setdefault("units", {})[f"{stage}:{unit_id}"] = {
            "stage": stage,
            "unit_id": str(unit_id),
            "status": "complete",
            "input_fingerprint": fp(input_value),
            "artifacts": [str(Path(item)) for item in artifacts],
            "details": dict(details or {}),
            "completed_at": time.time(),
        }
        if persist:
            self.save()

    def reusable(self, stage: str, unit_id: str, input_value: Any) -> bool:
        unit = (self.data.get("units") or {}).get(f"{stage}:{unit_id}") or {}
        if unit.get("status") != "complete" or unit.get("input_fingerprint") != fp(input_value):
            return False
        def _artifact_ok(item: str) -> bool:
            try:
                return Path(item).stat().st_size > 0
            except OSError:
                return False
        return all(_artifact_ok(item) for item in unit.get("artifacts") or [])

    def invalidate_unit(
        self,
        unit_id: str,
        stages: Iterable[str],
        reason: str = "unit_changed",
    ) -> list[str]:
        changed: list[str] = []
        wanted = set(stages)
        for key, unit in self.data.setdefault("units", {}).items():
            if (
                str(unit.get("unit_id")) == str(unit_id)
                and unit.get("stage") in wanted
                and unit.get("status") != "invalidated"
            ):
                unit["status"] = "invalidated"
                unit["reason"] = reason
                unit["invalidated_at"] = time.time()
                changed.append(key)
        if changed:
            self.save()
        return changed

    def pending(
        self,
        stage: str,
        unit_ids: Iterable[str],
        inputs: dict[str, Any],
    ) -> list[str]:
        return [
            str(item)
            for item in unit_ids
            if not self.reusable(stage, str(item), inputs[str(item)])
        ]
