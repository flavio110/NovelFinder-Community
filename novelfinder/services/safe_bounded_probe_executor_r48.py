from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import contextlib
import hashlib
import json
import math
import os
import shutil
import sqlite3
import struct
import subprocess
import tempfile
import time
import unicodedata
import wave
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

VERSION = "4.8"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, float(value)))


def _sha(*parts: Any) -> str:
    raw = "|".join(str(part) for part in parts).encode("utf-8", "replace")
    return hashlib.sha256(raw).hexdigest()


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + f".r48-{os.getpid()}.tmp")
    try:
        temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(temp, path)
    finally:
        try:
            if temp.exists():
                temp.unlink()
        except OSError:
            pass


@dataclass(frozen=True)
class SafeProbeConfig:
    enabled: bool = False
    automatic_safe_probe_execution: bool = False
    max_probes_per_cycle: int = 2
    max_seconds_per_probe: float = 4.0
    max_cpu_percent: float = 40.0
    max_temp_bytes: int = 8 * 1024 * 1024
    max_probe_definitions_per_transfer: int = 2
    automatic_arbitrary_probe_execution: bool = False
    automatic_install: bool = False
    automatic_promotion: bool = False
    automatic_stable_mutation: bool = False
    automatic_external_action: bool = False
    network_enabled: bool = False
    llm_enabled: bool = False
    gpu_enabled: bool = False
    persist_raw_text: bool = False
    use_private_credentials: bool = False
    allow_paid_api: bool = False

    @classmethod
    def from_mapping(cls, value: dict[str, Any] | None) -> "SafeProbeConfig":
        data = dict(value or {})
        kwargs = {name: data[name] for name in cls.__dataclass_fields__ if name in data}
        safe_when_unresolved = {
            "enabled": False,
            "automatic_safe_probe_execution": False,
            "max_cpu_percent": 40.0,
            "automatic_arbitrary_probe_execution": False,
            "automatic_install": False,
            "automatic_promotion": False,
            "automatic_stable_mutation": False,
            "automatic_external_action": False,
            "network_enabled": False,
            "llm_enabled": False,
            "gpu_enabled": False,
            "allow_paid_api": False,
        }
        for name, fallback in safe_when_unresolved.items():
            kwargs.setdefault(name, fallback)
        cfg = cls(**kwargs)
        return SafeProbeConfig(
            enabled=bool(cfg.enabled),
            automatic_safe_probe_execution=bool(cfg.automatic_safe_probe_execution),
            max_probes_per_cycle=max(1, min(3, int(cfg.max_probes_per_cycle))),
            max_seconds_per_probe=max(0.5, min(10.0, float(cfg.max_seconds_per_probe))),
            max_cpu_percent=max(40.0, min(85.0, float(cfg.max_cpu_percent))),
            max_temp_bytes=max(1024 * 1024, min(32 * 1024 * 1024, int(cfg.max_temp_bytes))),
            max_probe_definitions_per_transfer=max(1, min(2, int(cfg.max_probe_definitions_per_transfer))),
            automatic_arbitrary_probe_execution=False,
            automatic_install=False,
            automatic_promotion=False,
            automatic_stable_mutation=False,
            automatic_external_action=False,
            network_enabled=False,
            llm_enabled=False,
            gpu_enabled=False,
            persist_raw_text=False,
            use_private_credentials=False,
            allow_paid_api=False,
        )


class SafeBoundedProbeExecutorR48:
    """Allowlisted local probe executor for R4.7 bounded probe contracts.

    Only deterministic local micro-probes are executable. R4.8 never evaluates
    arbitrary code from evidence, never uses network/LLM/GPU, never touches user
    project media, never installs resources, and never mutates or promotes Stable.
    Successful or failed real measurements are forwarded to R4.6/R4.7 exactly
    once per probe execution using an observed_at dedupe key.
    """

    SAFE_ADAPTERS = ("cpu_local", "git_local", "ffmpeg_local")

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root).resolve()
        self.settings_path = self.root / "data" / "settings" / "safe_bounded_probe_executor_r48.json"
        self.base = self.root / "data" / "learning"
        self.base.mkdir(parents=True, exist_ok=True)
        self.database_path = self.base / "safe_bounded_probe_executor_r48.sqlite"
        self.report_path = self.base / "safe_bounded_probe_executor_r48.json"
        self.report_md_path = self.base / "safe_bounded_probe_executor_r48.md"
        self.executions_path = self.root / "data" / "evolution" / "safe_bounded_probe_executor_r48_executions.json"
        self.sandbox_root = self.base / "r48_sandbox"
        self.sandbox_root.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def config(self) -> SafeProbeConfig:
        return SafeProbeConfig.from_mapping(_read_json(self.settings_path))

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=30.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=30000")
        connection.execute("PRAGMA journal_mode=WAL")
        return connection

    @contextlib.contextmanager
    def _connection(self):
        connection = self._connect()
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS safe_probe_executions(
                    execution_id TEXT PRIMARY KEY,
                    transfer_id TEXT NOT NULL,
                    source_domain TEXT NOT NULL,
                    target_domain TEXT NOT NULL,
                    knowledge_kind TEXT NOT NULL,
                    fingerprint TEXT NOT NULL,
                    resource_ref_hash TEXT NOT NULL,
                    source_version TEXT NOT NULL,
                    adapter TEXT NOT NULL,
                    probe_name TEXT NOT NULL,
                    status TEXT NOT NULL,
                    success INTEGER,
                    gain REAL NOT NULL DEFAULT 0.0,
                    cost_delta REAL NOT NULL DEFAULT 0.0,
                    duration_ms REAL NOT NULL DEFAULT 0.0,
                    outcome_forwarded INTEGER NOT NULL DEFAULT 0,
                    observed_at TEXT NOT NULL,
                    reason TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_r48_transfer_probe
                    ON safe_probe_executions(transfer_id, probe_name, source_version);
                CREATE INDEX IF NOT EXISTS idx_r48_forward_state
                    ON safe_probe_executions(outcome_forwarded, status);
                """
            )

    def _cpu_percent(self) -> float | None:
        try:
            import psutil  # type: ignore
            return float(psutil.cpu_percent(interval=0.05))
        except Exception:
            return None

    def _r48_forwarded_count(self, transfer_id: str) -> int:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT COUNT(*) FROM safe_probe_executions WHERE transfer_id=? AND outcome_forwarded=1 AND status='executed'",
                (transfer_id,),
            ).fetchone()
        return int((row[0] if row else 0) or 0)

    def _r47_followup_probes(self) -> list[dict[str, Any]]:
        path = self.root / "data" / "learning" / "self_optimization_loop_r47.sqlite"
        if not path.is_file():
            return []
        connection = sqlite3.connect(path, timeout=15.0)
        connection.row_factory = sqlite3.Row
        try:
            rows = connection.execute(
                """SELECT * FROM optimization_candidates
                   WHERE loop_state='watchlist_after_outcome' AND outcome_count=1
                   ORDER BY priority DESC,effective_confidence DESC"""
            ).fetchall()
        except sqlite3.Error:
            return []
        finally:
            connection.close()
        followups: list[dict[str, Any]] = []
        for row in rows:
            transfer_id = str(row["transfer_id"])
            if self._r48_forwarded_count(transfer_id) != 1:
                continue
            followups.append({
                "transfer_id": transfer_id,
                "source_domain": str(row["source_domain"]),
                "target_domain": str(row["target_domain"]),
                "knowledge_kind": str(row["knowledge_kind"]),
                "fingerprint": str(row["fingerprint"]),
                "effective_confidence": float(row["effective_confidence"]),
                "sample_count": int(row["sample_count"]),
                "outcome_count": int(row["outcome_count"]),
                "success_count": int(row["success_count"]),
                "failure_count": int(row["failure_count"]),
                "priority": float(row["priority"]),
                "loop_state": "r48_followup_bounded_probe",
                "decision_reason": "second_distinct_probe_after_r48_outcome",
                "consumer_action": "r48_may_run_second_allowlisted_probe_only",
            })
        return followups

    def _r47_active_probes(self) -> list[dict[str, Any]]:
        path = self.root / "data" / "evolution" / "self_optimization_r47_active_probes.json"
        data = _read_json(path)
        rows = data.get("probes") or []
        if not rows:
            try:
                from novelfinder.services.self_optimization_loop_r47 import SelfOptimizationLoopR47
                report = SelfOptimizationLoopR47(self.root).run_cycle()
                rows = report.get("active_probes") or []
            except Exception:
                rows = []
        by_transfer: dict[str, dict[str, Any]] = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            if str(row.get("loop_state") or "") != "active_bounded_probe":
                continue
            if str(row.get("knowledge_kind") or "") != "resource_quality":
                continue
            transfer_id = str(row.get("transfer_id") or "")
            if transfer_id:
                by_transfer[transfer_id] = dict(row)
        for row in self._r47_followup_probes():
            transfer_id = str(row.get("transfer_id") or "")
            if transfer_id and transfer_id not in by_transfer:
                by_transfer[transfer_id] = row
        safe = list(by_transfer.values())
        safe.sort(key=lambda item: (float(item.get("priority") or 0.0), float(item.get("effective_confidence") or 0.0)), reverse=True)
        return safe

    def _r45_resources(self) -> tuple[str, dict[str, dict[str, Any]]]:
        path = self.root / "data" / "resource_intelligence" / "technology_scout_r45.json"
        data = _read_json(path)
        source_version = str(data.get("generated_at") or "unknown")
        mapping: dict[str, dict[str, Any]] = {}
        for item in data.get("shortlist") or []:
            if not isinstance(item, dict):
                continue
            resource_id = policy_dynamic_value('dyn_1c43120f9db3d4f1c3369fba', str(item.get("resource_id") or item.get("external_id") or ""))
            if not resource_id:
                continue
            fingerprint = _sha("resource_intelligence", "resource_quality", resource_id)[:32]
            row = {
                "resource_id": resource_id,
                "external_id": str(item.get("external_id") or ""),
                "kind": str(item.get("kind") or ""),
                "provider": str(item.get("provider") or ""),
                "installed": bool(item.get("installed")),
                "ready": bool(item.get("ready")),
                "capabilities": [str(x) for x in (item.get("capabilities") or []) if str(x)],
            }
            mapping[fingerprint] = row
        return source_version, mapping

    def _probe_specs(self, probe: dict[str, Any], resource: dict[str, Any]) -> tuple[str | None, list[str], str]:
        target = str(probe.get("target_domain") or "")
        external_id = str(resource.get("external_id") or "").casefold()
        kind = str(resource.get("kind") or "").casefold()
        caps = {str(x).casefold() for x in resource.get("capabilities") or []}

        if "gpu_compute" in caps or external_id.startswith("gpu:"):
            return None, [], "deferred_gpu_disabled"
        if kind == "model" or external_id.startswith("qwen") or str(resource.get("provider") or "").casefold() == "ollama" and kind == "model":
            return None, [], "deferred_llm_disabled"

        if external_id == "cpu" or "cpu_compute" in caps:
            specs = {
                "research": ["cpu_search_rank", "cpu_hash_dedup"],
                "translation": ["cpu_unicode_roundtrip", "cpu_segment_count"],
                "dubbing_tts": ["cpu_pcm_generate", "cpu_wave_roundtrip"],
                "audio_video": ["cpu_frame_checksum", "cpu_pcm_mix"],
                "maintenance_recovery": ["cpu_atomic_replace", "cpu_json_checkpoint"],
            }.get(target, [])
            return ("cpu_local", specs, "safe_cpu_target_microprobe") if specs else (None, [], "deferred_no_cpu_target_adapter")

        if external_id == "git" and target == "research":
            return "git_local", ["git_init_status", "git_rev_parse"], "safe_git_local_only"

        if external_id == "ffmpeg" and target in {"dubbing_tts", "audio_video"}:
            return "ffmpeg_local", ["ffmpeg_audio_transcode", "ffmpeg_audio_decode"], "safe_ffmpeg_local_file_only"

        if external_id == "ollama" or "text_generation" in caps or "embeddings" in caps:
            return None, [], "deferred_llm_disabled"
        return None, [], "deferred_no_safe_adapter"

    def scan(self) -> dict[str, Any]:
        source_version, resources = self._r45_resources()
        candidates = self._r47_active_probes()
        rows: list[dict[str, Any]] = []
        ready = 0
        deferred: dict[str, int] = {}
        cfg = self.config()
        for probe in candidates:
            fp = str(probe.get("fingerprint") or "")
            resource = policy_dynamic_value('dyn_f21c367041bcf7787ec661da', resources.get(fp))
            if resource is None:
                reason = "deferred_resource_not_resolved"
                adapter = None
                specs: list[str] = []
            else:
                adapter, specs, reason = self._probe_specs(probe, resource)
            specs = specs[: cfg.max_probe_definitions_per_transfer]
            if adapter and specs:
                ready += 1
            else:
                deferred[reason] = deferred.get(reason, 0) + 1
            rows.append({
                "transfer_id": str(probe.get("transfer_id") or ""),
                "target_domain": str(probe.get("target_domain") or ""),
                "fingerprint": fp,
                "adapter": adapter,
                "probe_names": specs,
                "state": "safe_adapter_ready" if adapter and specs else reason,
            })
        return {
            "version": VERSION,
            "state": "ready" if cfg.enabled else "disabled",
            "source_version": source_version,
            "candidate_count": len(candidates),
            "safe_adapter_ready_count": ready,
            "deferred_count": len(candidates) - ready,
            "deferred_reasons": deferred,
            "candidates": rows,
            "safe_adapters": list(self.SAFE_ADAPTERS),
            "automatic_safe_probe_execution": bool(cfg.automatic_safe_probe_execution),
            "automatic_arbitrary_probe_execution": False,
            "network_used": False,
            "llm_used": False,
            "gpu_used": False,
            "stable_mutation": False,
        }

    def _already_executed(self, execution_id: str) -> bool:
        with self._connection() as connection:
            row = connection.execute("SELECT execution_id FROM safe_probe_executions WHERE execution_id=?", (execution_id,)).fetchone()
            return row is not None

    def _record_execution(self, row: dict[str, Any]) -> None:
        with self._connection() as connection:
            connection.execute(
                """INSERT OR IGNORE INTO safe_probe_executions(
                    execution_id,transfer_id,source_domain,target_domain,knowledge_kind,fingerprint,
                    resource_ref_hash,source_version,adapter,probe_name,status,success,gain,cost_delta,
                    duration_ms,outcome_forwarded,observed_at,reason
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    row["execution_id"], row["transfer_id"], row["source_domain"], row["target_domain"],
                    row["knowledge_kind"], row["fingerprint"], row["resource_ref_hash"], row["source_version"],
                    row["adapter"], row["probe_name"], row["status"], row.get("success"), float(row.get("gain") or 0.0),
                    float(row.get("cost_delta") or 0.0), float(row.get("duration_ms") or 0.0),
                    int(row.get("outcome_forwarded") or 0), row["observed_at"], row["reason"],
                ),
            )

    def _set_forwarded(self, execution_id: str, value: int) -> None:
        with self._connection() as connection:
            connection.execute("UPDATE safe_probe_executions SET outcome_forwarded=? WHERE execution_id=?", (int(value), execution_id))

    def _downstream_outcome_exists(self, transfer_id: str, observed_at: str) -> bool:
        path = self.root / "data" / "learning" / "cross_domain_learning_r46.sqlite"
        if not path.is_file():
            return False
        connection = sqlite3.connect(path, timeout=15.0)
        try:
            row = connection.execute(
                "SELECT 1 FROM cross_domain_outcomes WHERE transfer_id=? AND observed_at=? LIMIT 1",
                (transfer_id, observed_at),
            ).fetchone()
            return row is not None
        except sqlite3.Error:
            return False
        finally:
            connection.close()

    def _send_outcome(self, transfer_id: str, *, success: bool, gain: float, cost_delta: float, observed_at: str) -> dict[str, Any]:
        from novelfinder.services.self_optimization_loop_r47 import SelfOptimizationLoopR47
        return SelfOptimizationLoopR47(self.root).record_probe_outcome(
            transfer_id,
            success=success,
            gain=gain,
            cost_delta=cost_delta,
            observed_at=observed_at,
        )

    def _forward_execution(self, row: dict[str, Any]) -> bool:
        if row.get("success") is None:
            return False
        if self._downstream_outcome_exists(str(row["transfer_id"]), str(row["observed_at"])):
            self._set_forwarded(str(row["execution_id"]), 1)
            return True
        try:
            self._set_forwarded(str(row["execution_id"]), 2)
            self._send_outcome(
                str(row["transfer_id"]),
                success=bool(row["success"]),
                gain=float(row.get("gain") or 0.0),
                cost_delta=float(row.get("cost_delta") or 0.0),
                observed_at=str(row["observed_at"]),
            )
            self._set_forwarded(str(row["execution_id"]), 1)
            return True
        except Exception:
            self._set_forwarded(str(row["execution_id"]), 3)
            return False

    def _find_git(self) -> Path | None:
        found = shutil.which("git")
        if found:
            return Path(found)
        for candidate in (
            Path(r"C:\Program Files\Git\cmd\git.exe"),
            Path(r"C:\Program Files\Git\bin\git.exe"),
        ):
            if candidate.is_file():
                return candidate
        return None

    def _find_ffmpeg(self) -> Path | None:
        for candidate in (
            self.root / ".runtime_tools" / "ffmpeg.exe",
            self.root / "ffmpeg.exe",
        ):
            if candidate.is_file():
                return candidate
        found = shutil.which("ffmpeg")
        return Path(found) if found else None

    @staticmethod
    def _subprocess(command: list[str], *, cwd: Path, timeout: float, env: dict[str, str] | None = None) -> tuple[bool, float, str]:
        started = time.perf_counter()
        try:
            completed = subprocess.run(
                command,
                cwd=str(cwd),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=False,
                timeout=timeout,
                shell=False,
            )
            elapsed = time.perf_counter() - started
            return completed.returncode == 0, elapsed, "ok" if completed.returncode == 0 else f"returncode_{completed.returncode}"
        except subprocess.TimeoutExpired:
            return False, time.perf_counter() - started, "timeout"
        except OSError as exc:
            return False, time.perf_counter() - started, type(exc).__name__

    def _make_wave(self, path: Path, frames: int = 8000, rate: int = 8000) -> None:
        with wave.open(str(path), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(rate)
            payload = bytearray()
            for index in range(frames):
                sample = int(9000 * math.sin(2.0 * math.pi * 440.0 * index / rate))
                payload.extend(struct.pack("<h", sample))
            out.writeframes(bytes(payload))

    def _cpu_probe(self, probe_name: str, sandbox: Path, cfg: SafeProbeConfig) -> tuple[bool, float, str]:
        started = time.perf_counter()
        ok = False
        reason = "unknown_cpu_probe"
        if probe_name == "cpu_search_rank":
            docs = [f"doc {i} alpha beta {'gamma' if i % 3 == 0 else 'delta'}" for i in range(240)]
            scores = sorted(((text.count("alpha") + 2 * text.count("gamma"), i) for i, text in enumerate(docs)), reverse=True)
            ok = bool(scores and scores[0][0] == 3)
            reason = "rank_contract_passed" if ok else "rank_contract_failed"
        elif probe_name == "cpu_hash_dedup":
            values = [f"item-{i % 128}" for i in range(1024)]
            unique = {hashlib.sha256(v.encode("ascii")).digest() for v in values}
            ok = len(unique) == 128
            reason = "hash_dedup_passed" if ok else "hash_dedup_failed"
        elif probe_name == "cpu_unicode_roundtrip":
            sample = "Cafe\u0301 | \u4e2d\u6587 | Portugues"
            nfc = unicodedata.normalize("NFC", sample)
            nfd = unicodedata.normalize("NFD", nfc)
            ok = unicodedata.normalize("NFC", nfd) == nfc and "\u4e2d\u6587" in nfc
            reason = "unicode_roundtrip_passed" if ok else "unicode_roundtrip_failed"
        elif probe_name == "cpu_segment_count":
            sample = ["linha um", "line two", "\u7b2c\u4e09\u884c", "line four"] * 256
            count = sum(1 for value in sample if value.strip())
            ok = count == 1024
            reason = "segment_contract_passed" if ok else "segment_contract_failed"
        elif probe_name == "cpu_pcm_generate":
            pcm = [int(8000 * math.sin(2 * math.pi * 220 * i / 8000)) for i in range(1600)]
            energy = sum(abs(x) for x in pcm)
            ok = len(pcm) == 1600 and energy > 100000
            reason = "pcm_generation_passed" if ok else "pcm_generation_failed"
        elif probe_name == "cpu_wave_roundtrip":
            path = sandbox / "probe.wav"
            self._make_wave(path, frames=800)
            with wave.open(str(path), "rb") as src:
                ok = src.getnchannels() == 1 and src.getframerate() == 8000 and src.getnframes() == 800
            reason = "wave_roundtrip_passed" if ok else "wave_roundtrip_failed"
        elif probe_name == "cpu_frame_checksum":
            frame = policy_dynamic_value('dyn_3c07d2edaa3a431f11f038ee', bytes((i * 31) % 256 for i in range(64 * 64 * 3)))
            digest = hashlib.sha256(frame).hexdigest()
            ok = len(frame) == 12288 and len(digest) == 64
            reason = "frame_checksum_passed" if ok else "frame_checksum_failed"
        elif probe_name == "cpu_pcm_mix":
            a = [int(5000 * math.sin(2 * math.pi * 220 * i / 8000)) for i in range(800)]
            b = [int(4000 * math.sin(2 * math.pi * 330 * i / 8000)) for i in range(800)]
            mixed = [max(-32768, min(32767, x + y)) for x, y in zip(a, b)]
            ok = len(mixed) == 800 and max(mixed) > 0 and min(mixed) < 0
            reason = "pcm_mix_passed" if ok else "pcm_mix_failed"
        elif probe_name == "cpu_atomic_replace":
            final = sandbox / "checkpoint.txt"
            temp = sandbox / "checkpoint.tmp"
            temp.write_text("r48-ok", encoding="ascii")
            os.replace(temp, final)
            ok = final.read_text(encoding="ascii") == "r48-ok"
            reason = "atomic_replace_passed" if ok else "atomic_replace_failed"
        elif probe_name == "cpu_json_checkpoint":
            final = sandbox / "checkpoint.json"
            _atomic_json(final, {"version": VERSION, "ok": True, "value": 48})
            data = json.loads(final.read_text(encoding="utf-8"))
            ok = data == {"ok": True, "value": 48, "version": VERSION}
            reason = "json_checkpoint_passed" if ok else "json_checkpoint_failed"
        elapsed = time.perf_counter() - started
        if elapsed > cfg.max_seconds_per_probe:
            return False, elapsed, "time_budget_exceeded"
        return ok, elapsed, reason

    def _git_probe(self, probe_name: str, sandbox: Path, cfg: SafeProbeConfig) -> tuple[bool | None, float, str]:
        git = self._find_git()
        if git is None:
            return None, 0.0, "deferred_git_not_found"
        repo = sandbox / "repo"
        repo.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env["GIT_TERMINAL_PROMPT"] = "0"
        env["GIT_CONFIG_NOSYSTEM"] = "1"
        ok, elapsed1, reason = self._subprocess([str(git), "init", "-q", str(repo)], cwd=sandbox, timeout=cfg.max_seconds_per_probe, env=env)
        if not ok:
            return False, elapsed1, "git_init_" + reason
        remaining = max(0.5, cfg.max_seconds_per_probe - elapsed1)
        if probe_name == "git_init_status":
            (repo / "probe.txt").write_text("r48\n", encoding="ascii")
            ok2, elapsed2, reason2 = self._subprocess([str(git), "status", "--porcelain"], cwd=repo, timeout=remaining, env=env)
            return ok2, elapsed1 + elapsed2, "git_status_passed" if ok2 else "git_status_" + reason2
        if probe_name == "git_rev_parse":
            ok2, elapsed2, reason2 = self._subprocess([str(git), "rev-parse", "--is-inside-work-tree"], cwd=repo, timeout=remaining, env=env)
            return ok2, elapsed1 + elapsed2, "git_rev_parse_passed" if ok2 else "git_rev_parse_" + reason2
        return False, elapsed1, "unknown_git_probe"

    def _ffmpeg_probe(self, probe_name: str, sandbox: Path, cfg: SafeProbeConfig) -> tuple[bool | None, float, str]:
        ffmpeg = self._find_ffmpeg()
        if ffmpeg is None:
            return None, 0.0, "deferred_ffmpeg_not_found"
        source = sandbox / "input.wav"
        self._make_wave(source)
        common = [str(ffmpeg), "-hide_banner", "-loglevel", "error", "-nostdin", "-hwaccel", "none", "-threads", "1"]
        if probe_name == "ffmpeg_audio_transcode":
            output = sandbox / "output.wav"
            command = common + ["-y", "-i", str(source), "-ar", "8000", "-ac", "1", str(output)]
            ok, elapsed, reason = self._subprocess(command, cwd=sandbox, timeout=cfg.max_seconds_per_probe)
            if ok:
                try:
                    with wave.open(str(output), "rb") as check:
                        ok = check.getnframes() > 0 and check.getframerate() == 8000
                except Exception:
                    ok = False
            return ok, elapsed, "ffmpeg_transcode_passed" if ok else "ffmpeg_transcode_" + reason
        if probe_name == "ffmpeg_audio_decode":
            command = common + ["-i", str(source), "-f", "null", "-"]
            ok, elapsed, reason = self._subprocess(command, cwd=sandbox, timeout=cfg.max_seconds_per_probe)
            return ok, elapsed, "ffmpeg_decode_passed" if ok else "ffmpeg_decode_" + reason
        return False, 0.0, "unknown_ffmpeg_probe"

    def _execute_probe(self, adapter: str, probe_name: str, cfg: SafeProbeConfig) -> tuple[bool | None, float, str]:
        with tempfile.TemporaryDirectory(prefix="probe-", dir=str(self.sandbox_root)) as tmp:
            sandbox = Path(tmp)
            if adapter == "cpu_local":
                return self._cpu_probe(probe_name, sandbox, cfg)
            if adapter == "git_local":
                return self._git_probe(probe_name, sandbox, cfg)
            if adapter == "ffmpeg_local":
                return self._ffmpeg_probe(probe_name, sandbox, cfg)
            return None, 0.0, "deferred_adapter_not_allowlisted"

    @staticmethod
    def _gain(success: bool, elapsed: float, budget: float) -> float:
        if not success:
            return -0.10
        margin = _clamp(1.0 - elapsed / max(0.001, budget))
        return round(0.03 + 0.07 * margin, 6)

    def _execution_row(self, probe: dict[str, Any], resource: dict[str, Any], source_version: str, adapter: str, probe_name: str, cfg: SafeProbeConfig) -> dict[str, Any]:
        execution_id = _sha(str(probe.get("transfer_id") or ""), probe_name, source_version)[:40]
        observed_at = utc_now()
        success, elapsed, reason = self._execute_probe(adapter, probe_name, cfg)
        if success is None:
            status = "deferred"
            gain = 0.0
        else:
            status = "executed"
            gain = self._gain(bool(success), elapsed, cfg.max_seconds_per_probe)
        return {
            "execution_id": execution_id,
            "transfer_id": str(probe.get("transfer_id") or ""),
            "source_domain": str(probe.get("source_domain") or "resource_intelligence"),
            "target_domain": str(probe.get("target_domain") or ""),
            "knowledge_kind": str(probe.get("knowledge_kind") or "resource_quality"),
            "fingerprint": str(probe.get("fingerprint") or ""),
            "resource_ref_hash": _sha(resource.get("resource_id") or resource.get("external_id") or "")[:24],
            "source_version": source_version,
            "adapter": adapter,
            "probe_name": probe_name,
            "status": status,
            "success": None if success is None else (1 if success else 0),
            "gain": gain,
            "cost_delta": round(float(elapsed), 6),
            "duration_ms": round(float(elapsed) * 1000.0, 3),
            "outcome_forwarded": 0,
            "observed_at": observed_at,
            "reason": reason,
        }

    def _public_execution(self, row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        get = row.__getitem__
        success_raw = get("success")
        return {
            "execution_id": str(get("execution_id")),
            "transfer_id": str(get("transfer_id")),
            "target_domain": str(get("target_domain")),
            "adapter": str(get("adapter")),
            "probe_name": str(get("probe_name")),
            "status": str(get("status")),
            "success": None if success_raw is None else bool(success_raw),
            "gain": round(float(get("gain")), 6),
            "cost_delta": round(float(get("cost_delta")), 6),
            "duration_ms": round(float(get("duration_ms")), 3),
            "outcome_forwarded": int(get("outcome_forwarded")) == 1,
            "reason": str(get("reason")),
            "observed_at": str(get("observed_at")),
        }

    def recent_executions(self, limit: int = 1) -> list[dict[str, Any]]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM safe_probe_executions ORDER BY observed_at DESC LIMIT ?",
                (max(1, min(200, int(limit))),),
            ).fetchall()
        return [self._public_execution(row) for row in rows]

    def summary(self) -> dict[str, Any]:
        with self._connection() as connection:
            counts = connection.execute(
                """SELECT COUNT(*) AS total,
                    SUM(CASE WHEN status='executed' THEN 1 ELSE 0 END) AS executed,
                    SUM(CASE WHEN status='deferred' THEN 1 ELSE 0 END) AS deferred,
                    SUM(CASE WHEN success=1 THEN 1 ELSE 0 END) AS succeeded,
                    SUM(CASE WHEN success=0 THEN 1 ELSE 0 END) AS failed,
                    SUM(CASE WHEN outcome_forwarded=1 THEN 1 ELSE 0 END) AS forwarded
                   FROM safe_probe_executions"""
            ).fetchone()
        cfg = self.config()
        return {
            "version": VERSION,
            "state": "ready" if cfg.enabled else "disabled",
            "execution_count": int((counts["total"] if counts else 0) or 0),
            "executed_count": int((counts["executed"] if counts else 0) or 0),
            "deferred_execution_count": int((counts["deferred"] if counts else 0) or 0),
            "success_count": int((counts["succeeded"] if counts else 0) or 0),
            "failure_count": int((counts["failed"] if counts else 0) or 0),
            "forwarded_outcome_count": int((counts["forwarded"] if counts else 0) or 0),
            "recent_executions": self.recent_executions(20),
            "automatic_safe_probe_execution": bool(cfg.automatic_safe_probe_execution),
            "automatic_arbitrary_probe_execution": False,
            "safe_adapters": list(self.SAFE_ADAPTERS),
            "max_probes_per_cycle": int(cfg.max_probes_per_cycle),
            "max_seconds_per_probe": float(cfg.max_seconds_per_probe),
            "network_used": False,
            "llm_used": False,
            "gpu_used": False,
            "automatic_install": False,
            "automatic_promotion": False,
            "automatic_stable_mutation": False,
            "automatic_external_action": False,
            "private_credentials_used": False,
            "paid_api_used": False,
            "raw_text_persisted": False,
            "project_files_modified": False,
            "r44_human_approval_preserved": True,
        }

    def run_cycle(self) -> dict[str, Any]:
        cfg = self.config()
        if not cfg.enabled or not cfg.automatic_safe_probe_execution:
            report = self.summary()
            report["generated_at"] = utc_now()
            report["cycle_executed"] = 0
            return report

        cpu = policy_dynamic_value('dyn_4291357bde756dcf1a884d0c', self._cpu_percent())
        if cpu is not None and cpu > policy_dynamic_value('dyn_35a75409191e1773c0181bdd', cfg.max_cpu_percent):
            report = self.summary()
            report.update({
                "generated_at": utc_now(),
                "cycle_executed": 0,
                "cycle_deferred": 0,
                "state": "paused_resources",
                "cpu_percent": round(cpu, 2),
                "cpu_limit_percent": cfg.max_cpu_percent,
            })
            _atomic_json(self.report_path, report)
            return report

        source_version, resources = self._r45_resources()
        candidates = self._r47_active_probes()
        executed_now: list[dict[str, Any]] = []
        deferred_now: dict[str, int] = {}
        for probe in candidates:
            if len(executed_now) >= cfg.max_probes_per_cycle:
                break
            fp = str(probe.get("fingerprint") or "")
            resource = policy_dynamic_value('dyn_849271b4f9807cc7b8bfc791', resources.get(fp))
            if resource is None:
                deferred_now["resource_not_resolved"] = deferred_now.get("resource_not_resolved", 0) + 1
                continue
            adapter, specs, reason = self._probe_specs(probe, resource)
            specs = specs[: cfg.max_probe_definitions_per_transfer]
            if not adapter or not specs:
                deferred_now[reason] = deferred_now.get(reason, 0) + 1
                continue
            next_name = None
            for probe_name in specs:
                execution_id = _sha(str(probe.get("transfer_id") or ""), probe_name, source_version)[:40]
                if not self._already_executed(execution_id):
                    next_name = probe_name
                    break
            if next_name is None:
                continue
            row = self._execution_row(probe, resource, source_version, adapter, next_name, cfg)
            self._record_execution(row)
            if row.get("success") is not None:
                row["outcome_forwarded"] = 1 if self._forward_execution(row) else 0
            executed_now.append(self._public_execution(row))

        report = self.summary()
        report.update({
            "generated_at": utc_now(),
            "cycle_executed": len(executed_now),
            "cycle_deferred": sum(deferred_now.values()),
            "cycle_deferred_reasons": deferred_now,
            "cycle_results": executed_now,
            "cpu_percent": None if cpu is None else round(cpu, 2),
            "cpu_limit_percent": cfg.max_cpu_percent,
        })
        _atomic_json(self.report_path, report)
        _atomic_json(
            self.executions_path,
            {
                "version": VERSION,
                "generated_at": report["generated_at"],
                "purpose": "real local allowlisted bounded probe outcomes forwarded to R4.6/R4.7",
                "cycle_results": executed_now,
                "automatic_safe_probe_execution": True,
                "automatic_arbitrary_probe_execution": False,
                "network_used": False,
                "llm_used": False,
                "gpu_used": False,
                "stable_mutation": False,
            },
        )
        self._write_markdown(report)
        return report

    def self_test(self) -> dict[str, Any]:
        cfg = self.config()
        started = time.perf_counter()
        with tempfile.TemporaryDirectory(prefix="selftest-", dir=str(self.sandbox_root)) as tmp:
            ok, elapsed, reason = self._cpu_probe("cpu_atomic_replace", Path(tmp), cfg)
        return {
            "version": VERSION,
            "state": "pass" if ok else "fail",
            "probe": "cpu_atomic_replace",
            "duration_ms": round((time.perf_counter() - started) * 1000.0, 3),
            "probe_elapsed_ms": round(elapsed * 1000.0, 3),
            "reason": reason,
            "outcome_forwarded": False,
            "user_evidence_modified": False,
            "network_used": False,
            "llm_used": False,
            "gpu_used": False,
            "stable_mutation": False,
            "project_files_modified": False,
        }

    def _write_markdown(self, report: dict[str, Any]) -> None:
        lines = [
            "# NovelFinder Safe Bounded Probe Executor R4.8",
            "",
            f"- State: `{report.get('state')}`",
            f"- Executions: `{report.get('execution_count')}`",
            f"- Outcomes forwarded: `{report.get('forwarded_outcome_count')}`",
            f"- Executed this cycle: `{report.get('cycle_executed', 0)}`",
            "- Safe adapters: `cpu_local`, `git_local`, `ffmpeg_local`",
            "- Arbitrary probe execution: `false`",
            "- Network / LLM / GPU: `false / false / false`",
            "- Stable mutation / install / promotion: `false / false / false`",
            "",
        ]
        self.report_md_path.write_text("\n".join(lines), encoding="utf-8")
