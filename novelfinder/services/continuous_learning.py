"""Continuous-learning background controller.

Runs a low-priority in-process daemon only when explicitly enabled.  The worker
monitors machine resources, yields to the main NovelFinder pipeline, and records
lightweight local learning evidence without spending network/API quota unless a
future bounded research adapter is explicitly enabled.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote


class ContinuousLearningController:
    def __init__(self, project_root: Path) -> None:
        self.project_root = Path(project_root)
        self.state_path = self.project_root / "data" / "learning" / "continuous_learning_state.json"
        self._running = False
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.RLock()

    def _read(self) -> dict[str, Any] | None:
        if not self.state_path.exists():
            return {}
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8-sig"))
        except Exception:
            return None
        return data if isinstance(data, dict) else None

    def _load(self) -> dict[str, Any]:
        return self._read() or {}

    def _update(self, changes: dict[str, Any]) -> bool:
        with self._lock:
            data = self._read()
            if data is None:
                return False
            merged = {**data, **changes}
            if merged != data:
                from novelfinder.services.safe_io import atomic_write_json
                atomic_write_json(self.state_path, merged, attempts=5)
            return True

    def settings(self) -> dict[str, Any]:
        return self._load().get("settings", {})

    def configure(self, settings: dict[str, Any]) -> dict[str, Any]:
        self._update({"settings": settings})
        if not bool(settings.get("enabled", False)):
            self._stop.set()
            self._wake.set()
        return settings

    def _main_pipeline_busy(self) -> bool:
        database_path = self.project_root / "data" / "runtime_activity.sqlite"
        if not database_path.is_file():
            return False
        try:
            conn = sqlite3.connect(f"file:{database_path}?mode=ro", uri=True, timeout=0.25)
            try:
                row = conn.execute(
                    "SELECT 1 FROM activity WHERE state IN ('running','active','processing') "
                    "AND updated_at >= ? LIMIT 1",
                    (time.time() - 90.0,),
                ).fetchone()
            finally:
                conn.close()
            return row is not None
        except Exception:
            return False

    def _local_artifact_snapshot(self) -> dict[str, Any]:
        roots = [
            self.project_root / "data" / "translations",
            self.project_root / "data" / "dubbing",
            self.project_root / "data" / "projects",
            self.project_root / "data" / "memory",
            # Film and lesson observations are study candidates, not approved model training.
            self.project_root / "data" / "learning" / "source_films",
        ]
        count = 0
        newest = 0.0
        by_kind: dict[str, int] = {}
        for root in roots:
            if not root.is_dir():
                continue
            kind = root.name
            kind_count = 0
            try:
                for path in root.rglob("*"):
                    if not path.is_file():
                        continue
                    suffix = path.suffix.lower()
                    if suffix not in {".json", ".jsonl", ".srt", ".vtt", ".txt", ".md"}:
                        continue
                    kind_count += 1
                    count += 1
                    try:
                        newest = max(newest, path.stat().st_mtime)
                    except OSError:
                        pass
                    if count >= 2000:
                        break
            except OSError:
                pass
            if kind_count:
                by_kind[kind] = kind_count
            if count >= 2000:
                break
        return {
            "count": count,
            "newest_mtime": newest or None,
            "learning_by_system": [{"kind": k, "samples": v} for k, v in sorted(by_kind.items())],
        }

    def _runtime_payload(self, *, state: str, message: str, resources: dict[str, Any],
                         decision: dict[str, Any], summary: dict[str, Any],
                         last_outcome: dict[str, Any] | None = None) -> dict[str, Any]:
        return {
            "state": state,
            "message": message,
            "resources": resources,
            "resource_decision": decision,
            "summary": summary,
            "last_outcome": last_outcome or {},
            "updated_at": time.time(),
            "worker_alive": self._running,
        }

    def _cycle(self) -> None:
        from novelfinder.services.runtime_resource_governor import resource_snapshot

        data = self._load()
        settings = data.get("settings") or {}
        if not bool(settings.get("enabled", False)):
            self._update({"runtime": self._runtime_payload(
                state="disabled",
                message="Aprendizado contínuo desativado nas configurações.",
                resources={},
                decision={"ai_device": "deterministic"},
                summary=(data.get("runtime") or {}).get("summary") or {},
            )})
            return

        resources = resource_snapshot(self.project_root, force=True)
        gpu = resources.get("gpu") or {}
        summary = dict((data.get("runtime") or {}).get("summary") or {})
        summary.setdefault("runs", 0)
        summary.setdefault("useful_runs", 0)
        summary.setdefault("learned_sources", 0)
        summary.setdefault("learned_artifacts", 0)
        summary.setdefault("learning_by_system", [])

        if self._main_pipeline_busy():
            self._update({"runtime": self._runtime_payload(
                state="paused_novelfinder",
                message="Pipeline principal ativo; aprendizado contínuo aguardando.",
                resources=resources,
                decision={"ai_device": "deterministic"},
                summary=summary,
            )})
            return

        cpu_limit = float(settings.get("max_cpu_percent", 70.0))
        gpu_limit = float(settings.get("max_gpu_utilization", 65.0))
        temp_limit = float(settings.get("max_gpu_temperature_c", 74.0))
        cpu = float(resources.get("cpu_ewma_percent") or resources.get("cpu_percent") or 0.0)
        gpu_util = float(gpu.get("utilization_ewma_percent") or gpu.get("utilization_percent") or 0.0)
        gpu_temp = gpu.get("temperature_ewma_c")
        if gpu_temp is None:
            gpu_temp = gpu.get("temperature_c")
        resource_blocked = cpu > cpu_limit or (gpu.get("available") and (
            gpu_util > gpu_limit or (gpu_temp is not None and float(gpu_temp) > temp_limit)
        ))
        if resource_blocked:
            self._update({"runtime": self._runtime_payload(
                state="paused_resources",
                message=f"Recursos acima do limite seguro (CPU {cpu:.0f}% / limite {cpu_limit:.0f}%).",
                resources=resources,
                decision={"ai_device": "deterministic"},
                summary=summary,
            )})
            return

        local = self._local_artifact_snapshot()
        previous_count = int(summary.get("learned_artifacts") or 0)
        current_count = int(local.get("count") or 0)
        summary["runs"] = int(summary.get("runs") or 0) + 1
        summary["learned_artifacts"] = current_count
        summary["learning_by_system"] = local.get("learning_by_system") or []
        useful = current_count > previous_count
        if useful:
            summary["useful_runs"] = int(summary.get("useful_runs") or 0) + 1

        use_gpu = bool(settings.get("use_gpu", False)) and bool(gpu.get("available"))
        ai_device = "gpu" if use_gpu else ("cpu" if bool(settings.get("use_local_ai", True)) else "deterministic")
        state = "improved" if useful else "monitoring"
        message = (
            f"Ciclo local concluído; {current_count} artefato(s) de conhecimento observados."
            if useful else
            "Nenhuma mudança local nova; monitorando recursos para o próximo ciclo."
        )
        outcome = {
            "useful": useful,
            "local_artifacts": current_count,
            "newest_artifact_mtime": local.get("newest_mtime"),
            "ai_device": ai_device,
            "public_web_used": False,
            "api_quota_used": False,
        }
        self._update({"runtime": self._runtime_payload(
            state=state,
            message=message,
            resources=resources,
            decision={"ai_device": ai_device},
            summary=summary,
            last_outcome=outcome,
        )})

    def _loop(self) -> None:
        self._running = True
        try:
            while not self._stop.is_set():
                try:
                    self._cycle()
                except Exception as exc:
                    data = self._load()
                    previous = data.get("runtime") or {}
                    self._update({"runtime": {
                        **previous,
                        "state": "error",
                        "message": f"{type(exc).__name__}: {exc}"[:240],
                        "updated_at": time.time(),
                        "worker_alive": True,
                    }})
                settings = self.settings()
                delay = max(10.0, min(3600.0, float(settings.get("check_seconds", 45) or 45)))
                self._wake.wait(delay)
                self._wake.clear()
        finally:
            self._running = False

    def ensure_running(self) -> None:
        settings = self.settings()
        if not bool(settings.get("enabled", False)):
            return
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                self._running = True
                return
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._loop,
                name="novelfinder-continuous-learning",
                daemon=True,
            )
            self._thread.start()

    def wake(self) -> None:
        self._update({"last_wake": time.time()})
        self.ensure_running()
        self._wake.set()

    def status(self) -> dict[str, Any]:
        data = self._load()
        settings = data.get("settings", {})
        runtime = data.get("runtime") if isinstance(data.get("runtime"), dict) else {}
        if not bool(settings.get("enabled", False)):
            state = "disabled"
            message = "Aprendizado contínuo desativado nas configurações."
        elif runtime:
            state = str(runtime.get("state") or "starting")
            message = str(runtime.get("message") or "Preparando o aprendizado contínuo.")
        else:
            state = "starting"
            message = "Preparando o aprendizado contínuo."
        return {
            "running": bool(self._thread is not None and self._thread.is_alive()),
            "state": state,
            "message": message,
            "last_wake": data.get("last_wake"),
            "settings": settings,
            "resources": runtime.get("resources") or {},
            "resource_decision": runtime.get("resource_decision") or {},
            "summary": runtime.get("summary") or {},
            "last_outcome": runtime.get("last_outcome") or {},
            "updated_at": runtime.get("updated_at"),
            "state_file_readable": self._read() is not None,
        }


def install_continuous_learning(project_root: Path) -> ContinuousLearningController:
    return ContinuousLearningController(project_root)


class ContinuousLearningEngine:
    """Summarize verified local evidence without exporting text or training."""

    def __init__(self, project_root: Path | str) -> None:
        self.project_root = Path(project_root).resolve()
        self.memory_path = self.project_root / "data" / "learning" / "evolutionary_memory.sqlite"

    def consolidate_local_learning(self, maximum: int = 8) -> dict[str, Any]:
        try:
            limit = max(1, min(40, int(maximum)))
        except (TypeError, ValueError, OverflowError):
            limit = 8
        if not self.memory_path.is_file():
            return {
                "state": "no_verified_evidence",
                "reason": "memory_store_missing",
                "new_lessons": 0,
                "verified_translations": 0,
                "verified_facts": 0,
                "groups": [],
                "training_performed": False,
                "writes_performed": False,
                "worker_wake_supported": False,
            }

        connection: sqlite3.Connection | None = None
        try:
            uri = f"file:{quote(self.memory_path.as_posix(), safe='/:')}?mode=ro"
            connection = sqlite3.connect(uri, uri=True, timeout=0.5)
            connection.row_factory = sqlite3.Row
            tables = {
                str(row["name"])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            translations = 0
            facts = 0
            groups: list[dict[str, Any]] = []
            if "translations" in tables:
                translations = int(connection.execute(
                    "SELECT COUNT(*) FROM translations WHERE verified=1"
                ).fetchone()[0])
                groups.extend(
                    {
                        "kind": "translation_pair",
                        "source_language": str(row["source_language"] or "")[:24],
                        "target_language": str(row["target_language"] or "")[:24],
                        "verified_count": int(row["verified_count"]),
                    }
                    for row in connection.execute(
                        "SELECT source_language, target_language, COUNT(*) AS verified_count "
                        "FROM translations WHERE verified=1 "
                        "GROUP BY source_language, target_language "
                        "ORDER BY verified_count DESC, source_language, target_language LIMIT ?",
                        (limit,),
                    ).fetchall()
                )
            if "facts" in tables:
                facts = int(connection.execute(
                    "SELECT COUNT(*) FROM facts WHERE verified=1"
                ).fetchone()[0])
                remaining = max(0, limit - len(groups))
                if remaining:
                    groups.extend(
                        {
                            "kind": "verified_fact_type",
                            "fact_type": str(row["kind"] or "")[:80],
                            "verified_count": int(row["verified_count"]),
                        }
                        for row in connection.execute(
                            "SELECT kind, COUNT(*) AS verified_count FROM facts "
                            "WHERE verified=1 GROUP BY kind "
                            "ORDER BY verified_count DESC, kind LIMIT ?",
                            (remaining,),
                        ).fetchall()
                    )
        except (OSError, sqlite3.Error, ValueError, TypeError):
            return {
                "state": "unavailable",
                "reason": "memory_schema_unavailable",
                "new_lessons": 0,
                "verified_translations": 0,
                "verified_facts": 0,
                "groups": [],
                "training_performed": False,
                "writes_performed": False,
                "worker_wake_supported": False,
            }
        finally:
            if connection is not None:
                connection.close()

        evidence_count = translations + facts
        return {
            "state": "evidence_ready_for_review" if evidence_count else "no_verified_evidence",
            "reason": "summary_only_no_training",
            "new_lessons": 0,
            "verified_translations": translations,
            "verified_facts": facts,
            "groups": groups,
            "training_performed": False,
            "writes_performed": False,
            "worker_wake_supported": False,
        }
