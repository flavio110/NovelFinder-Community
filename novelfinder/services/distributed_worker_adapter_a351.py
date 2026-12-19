"""NF-WORKER01 distributed-worker health and eligibility probe.

The principal only marks the worker eligible after network, heartbeat, storage
and the bounded A351 SSH transport are all proven.  Missing configuration keeps
legacy/test roots safely unavailable instead of probing the owner's LAN.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import socket
import subprocess
import time
from typing import Any

UNAVAILABLE_REASON = (
    "worker n\u00e3o configurado: rede, SSH, protocolo e armazenamento n\u00e3o foram verificados"
)
DISABLED_REASON = "worker desativado: enabled precisa ser o booleano JSON true"


class RemotePreExecutionRejection(RuntimeError):
    """Typed correlated rejection; legacy SSH transport never emits this type.

    A future protocol parser must prove correlation before constructing it.
    Ordinary transport errors remain uncertain.
    """
    def __init__(self, *, error_code: str, request_id: str,
                 expected_job_id: str, operation: str) -> None:
        super().__init__(error_code)
        self.error_code = error_code
        self.request_id = request_id
        self.expected_job_id = expected_job_id
        self.operation = operation


class DistributedWorkerAdapter:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.config_path = self.root / "data" / "config" / "distributed_worker.json"
        self.config = self._load_config()
        self.share = Path(str(self.config.get("share") or "N:\\")) if self.config else Path("N:\\")

    def _load_config(self) -> dict[str, Any]:
        if not self.config_path.is_file():
            return {}
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8-sig"))
        except Exception:
            return {}
        return data if isinstance(data, dict) else {}

    def _known_hosts_path(self) -> Path | None:
        configured = str(self.config.get("known_hosts") or "").strip()
        if not configured:
            return None
        root = self.root.resolve()
        path = Path(configured)
        if not path.is_absolute():
            path = root / path
        path = path.resolve()
        if path.drive.casefold() != root.drive.casefold():
            return None
        if path.is_relative_to(self.share.resolve()):
            return None
        return path

    @staticmethod
    def _tcp_open(host: str, port: int, timeout: float = 1.5) -> bool:
        try:
            addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError:
            return False
        addresses.sort(key=lambda address: address[0] != socket.AF_INET)
        for family, socktype, proto, _, sockaddr in addresses:
            try:
                with socket.socket(family, socktype, proto) as probe:
                    probe.settimeout(timeout)
                    probe.connect(sockaddr)
                return True
            except OSError:
                continue
        return False

    def _executor_package_state(self) -> dict[str, Any]:
        agent = self.share / "agent" / "a351"
        manifest_path = agent / "worker-package-hashes.json"
        evidence_path = agent / "principal-a351-evidence.json"
        source_path = agent / "worker_executor.py"
        expected = ""
        installed = ""
        source_hash = ""
        package_ready = False
        evidence_success = False
        try:
            import hashlib
            manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
            for entry in manifest if isinstance(manifest, list) else []:
                if str(entry.get("name") or "") == "worker_executor.py":
                    expected = str(entry.get("sha256") or "").upper()
                    break
            if source_path.is_file():
                source_hash = hashlib.sha256(source_path.read_bytes()).hexdigest().upper()
            package_ready = bool(expected and source_hash and expected == source_hash)
        except Exception:
            package_ready = False
        try:
            evidence = json.loads(evidence_path.read_text(encoding="utf-8-sig"))
            installed = str(evidence.get("executor_sha256") or "").upper()
            evidence_success = evidence.get("success") is True
        except Exception:
            installed = ""
        installed_matches_package = bool(package_ready and evidence_success and installed and installed == expected)
        return {
            "package_ready": package_ready,
            "expected_executor_sha256": expected,
            "installed_executor_sha256": installed,
            "installed_matches_package": installed_matches_package,
            "installation_evidence_success": evidence_success,
            "update_pending": bool(package_ready and not installed_matches_package),
        }

    @staticmethod
    def _heartbeat_age(payload: dict[str, Any]) -> float | None:
        try:
            stamp = datetime.fromisoformat(str(payload.get("timestamp") or "").replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            return max(0.0, (datetime.now(timezone.utc) - stamp.astimezone(timezone.utc)).total_seconds())
        except Exception:
            return None

    def passive_status(self, *, wait_timeout: float | None = None,
                       result_ttl: float = 0.0) -> dict[str, Any]:
        # Explicit bounded callers (TTS admission/prefetch) share the existing
        # process-isolated probe. The raw child entry uses the default arguments.
        if wait_timeout is not None or result_ttl != 0.0:
            from .worker_health_process import isolated_worker_status
            return isolated_worker_status(
                self.root, passive=True, wait_timeout=wait_timeout,
                result_ttl=result_ttl,
            )
        if not self.config:
            return {"eligible": False, "checked": False, "passive": True, "reasons": [UNAVAILABLE_REASON]}
        if self.config.get("enabled") is not True:
            return {"eligible": False, "checked": False, "passive": True, "reasons": [DISABLED_REASON]}
        expected_node = str(self.config.get("expected_node") or "NF-WORKER01")
        max_age = float(self.config.get("max_heartbeat_age_seconds") or 30.0)
        heartbeat_rel = str(self.config.get("heartbeat") or "status/heartbeat.json")
        heartbeat_path = self.share / Path(heartbeat_rel.replace("/", "\\"))
        storage_ready = self.share.is_dir()
        heartbeat: dict[str, Any] = {}
        if storage_ready and heartbeat_path.is_file():
            try:
                loaded = json.loads(heartbeat_path.read_text(encoding="utf-8-sig"))
                heartbeat = loaded if isinstance(loaded, dict) else {}
            except Exception:
                heartbeat = {}
        age = self._heartbeat_age(heartbeat) if heartbeat else None
        heartbeat_online = bool(
            heartbeat
            and heartbeat.get("node_id") == expected_node
            and str(heartbeat.get("state") or "").upper() == "ONLINE"
            and age is not None
            and age <= max_age
        )
        cpu = dict(heartbeat.get("cpu") or {})
        memory = dict(heartbeat.get("memory") or {})
        disk = dict(heartbeat.get("disk_e") or {})
        key_path = Path(str(self.config.get("private_key") or (Path.home() / ".ssh" / "novelfinder_worker_a351")))
        known_hosts = self._known_hosts_path()
        protocol_files_ready = bool(key_path.is_file() and known_hosts and known_hosts.is_file())
        eligible = bool(
            heartbeat_online and storage_ready and protocol_files_ready
            and float(cpu.get("percent") or 0.0) <= 85.0
            and float(memory.get("available_gb") or 0.0) >= 2.0
            and float(disk.get("free_gb") or 0.0) >= 5.0
        )
        executor_package = self._executor_package_state()
        return {
            "eligible": eligible, "checked": True, "passive": True,
            "host": str(self.config.get("host") or "NF-WORKER01"),
            "heartbeat_age_seconds": round(age, 1) if age is not None else None,
            "heartbeat_valid_for_seconds": max(0.0, max_age - age) if age is not None else 0.0,
            "heartbeat_online": heartbeat_online, "storage_ready": storage_ready,
            "protocol_files_ready": protocol_files_ready,
            "cpu": cpu, "memory": memory, "disk": disk,
            "capabilities": dict(heartbeat.get("capabilities") or {}),
            "executor_package": executor_package,
        }

    def _passive_status_probe(self) -> dict[str, Any]:
        """Compatibility entry point for the isolated health-probe worker."""
        return self.passive_status()

    def status(self) -> dict[str, Any]:
        if not self.config:
            return {"eligible": False, "checked": False, "reasons": [UNAVAILABLE_REASON]}
        if self.config.get("enabled") is not True:
            return {"eligible": False, "checked": False, "reasons": [DISABLED_REASON]}

        host = str(self.config.get("host") or "NF-WORKER01")
        expected_node = str(self.config.get("expected_node") or "NF-WORKER01")
        max_age = float(self.config.get("max_heartbeat_age_seconds") or 30.0)
        heartbeat_rel = str(self.config.get("heartbeat") or "status/heartbeat.json")
        heartbeat_path = self.share / Path(heartbeat_rel.replace("/", "\\"))
        reasons: list[str] = []

        # Independent read-only TCP checks share one wait window. Do not touch
        # the share or authenticate SSH when the required SMB transport fails.
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=2, thread_name_prefix="nf-worker-tcp") as pool:
            ssh_future = pool.submit(self._tcp_open, host, 22)
            smb_future = pool.submit(self._tcp_open, host, 445)
            ssh_open = ssh_future.result()
            smb_open = smb_future.result()
        if not smb_open:
            return {
                "eligible": False, "checked": False,
                "reasons": ["SMB 445 indisponivel"],
                "host": host, "storage_path": str(self.share),
                "heartbeat_age_seconds": None, "heartbeat_valid_for_seconds": 0.0,
                "heartbeat_online": False, "storage_ready": False,
                "network": {"ssh_22": ssh_open, "smb_445": False},
                "protocol": {"a351_files": False, "ssh_auth_ready": False},
                "contract_match": False, "cpu": {}, "memory": {}, "disk": {},
                "capabilities": {},
                "executor_package": {
                    "checked": False, "package_ready": False,
                    "expected_executor_sha256": "", "installed_executor_sha256": "",
                    "installed_matches_package": False, "installation_evidence_success": False,
                    "update_pending": False,
                },
                "deferred_checks": ["storage", "heartbeat", "ssh_auth", "executor_package"],
            }
        storage_ready = self.share.is_dir()
        if not smb_open:
            reasons.append("SMB 445 indisponivel")
        if not storage_ready:
            reasons.append(f"armazenamento indisponivel: {self.share}")

        heartbeat: dict[str, Any] = {}
        if storage_ready and heartbeat_path.is_file():
            try:
                loaded = json.loads(heartbeat_path.read_text(encoding="utf-8-sig"))
                heartbeat = loaded if isinstance(loaded, dict) else {}
            except Exception as exc:
                reasons.append(f"heartbeat invalido: {type(exc).__name__}")
        else:
            reasons.append("heartbeat ausente")

        # Local observation instant, immediately before age calculation.
        heartbeat_sample_monotonic = time.monotonic()
        age = self._heartbeat_age(heartbeat) if heartbeat else None
        heartbeat_online = bool(
            heartbeat
            and heartbeat.get("node_id") == expected_node
            and str(heartbeat.get("state") or "").upper() == "ONLINE"
            and age is not None
            and age <= max_age
        )
        if heartbeat and heartbeat.get("node_id") != expected_node:
            reasons.append("identidade do worker divergente")
        if age is None and heartbeat:
            reasons.append("timestamp do heartbeat invalido")
        elif age is not None and age > max_age:
            reasons.append(f"heartbeat atrasado: {age:.0f}s")
        if heartbeat and str(heartbeat.get("state") or "").upper() != "ONLINE":
            reasons.append("worker nao esta ONLINE")

        cpu = dict(heartbeat.get("cpu") or {})
        memory = dict(heartbeat.get("memory") or {})
        disk = dict(heartbeat.get("disk_e") or {})
        if heartbeat_online:
            if float(cpu.get("percent") or 0.0) > 85.0:
                reasons.append("CPU do worker acima de 85%")
            if float(memory.get("available_gb") or 0.0) < 2.0:
                reasons.append("RAM livre do worker abaixo de 2 GB")
            if float(disk.get("free_gb") or 0.0) < 5.0:
                reasons.append("disco livre do worker abaixo de 5 GB")

        key_path = Path(str(self.config.get("private_key") or (Path.home() / ".ssh" / "novelfinder_worker_a351")))
        known_hosts = self._known_hosts_path()
        protocol_files_ready = bool(known_hosts and known_hosts.is_file())
        ssh_auth_ready = False
        ssh_auth_error_type = ""
        probe = None
        if ssh_open and key_path.is_file() and protocol_files_ready:
            try:
                import paramiko
                probe = paramiko.SSHClient()
                probe.load_host_keys(str(known_hosts))
                probe.set_missing_host_key_policy(paramiko.RejectPolicy())
                probe.connect(
                    hostname=host, username="flavio", key_filename=str(key_path),
                    look_for_keys=False, allow_agent=False, timeout=3,
                    banner_timeout=3, auth_timeout=5,
                )
                ssh_auth_ready = True
            except Exception as exc:
                # Keep diagnostics actionable without exposing key paths or server text.
                ssh_auth_error_type = type(exc).__name__[:80]
            finally:
                if probe is not None:
                    try:
                        probe.close()
                    except Exception:
                        pass
        contract_match = bool(ssh_auth_ready and heartbeat_online)
        if not ssh_open:
            reasons.append("SSH 22 indisponivel")
        elif not key_path.is_file():
            reasons.append("chave SSH A351 do principal ausente")
        elif not protocol_files_ready:
            reasons.append("host key A351 local, independente do SMB, ausente")
        elif not ssh_auth_ready:
            detail = f" ({ssh_auth_error_type})" if ssh_auth_error_type else ""
            reasons.append("autenticacao SSH A351 falhou" + detail)

        eligible = bool(
            heartbeat_online
            and storage_ready
            and smb_open
            and contract_match
            and float(cpu.get("percent") or 0.0) <= 85.0
            and float(memory.get("available_gb") or 0.0) >= 2.0
            and float(disk.get("free_gb") or 0.0) >= 5.0
        )
        executor_package = self._executor_package_state()
        return {
            "eligible": eligible,
            "checked": True,
            "reasons": reasons,
            "host": host,
            "storage_path": str(self.share),
            "heartbeat_age_seconds": round(age, 1) if age is not None else None,
            "heartbeat_sample_monotonic": heartbeat_sample_monotonic,
            "heartbeat_sample_age_seconds": age,
            "heartbeat_valid_for_seconds": max(0.0, max_age - age) if age is not None else 0.0,
            "heartbeat_online": heartbeat_online,
            "storage_ready": storage_ready,
            "network": {"ssh_22": ssh_open, "smb_445": smb_open},
            "protocol": {"a351_files": protocol_files_ready, "ssh_auth_ready": ssh_auth_ready},
            "contract_match": contract_match,
            "cpu": cpu,
            "memory": memory,
            "disk": disk,
            "capabilities": dict(heartbeat.get("capabilities") or {}),
            "executor_package": executor_package,
        }

    def _status_probe(self) -> dict[str, Any]:
        """Compatibility entry point for the isolated health-probe worker."""
        return self.status()

    def _remote(self, spec: dict[str, Any]) -> dict[str, Any]:
        from .distributed_worker_executor_a351 import validate
        import paramiko

        validate(spec)
        host = str(self.config.get("host") or "NF-WORKER01")
        expected_node = str(self.config.get("expected_node") or "NF-WORKER01")
        key_path = Path(str(self.config.get("private_key") or (Path.home() / ".ssh" / "novelfinder_worker_a351")))
        known_hosts = self._known_hosts_path()
        if not key_path.is_file() or not known_hosts or not known_hosts.is_file():
            raise RuntimeError("A351_SSH_MATERIAL_MISSING")

        client = paramiko.SSHClient()
        client.load_host_keys(str(known_hosts))
        client.set_missing_host_key_policy(paramiko.RejectPolicy())
        try:
            client.connect(
                hostname=host, username="flavio", key_filename=str(key_path),
                look_for_keys=False, allow_agent=False, timeout=5,
                banner_timeout=5, auth_timeout=8,
            )
            stdin, stdout, stderr = client.exec_command("nf-compute", timeout=155)
            stdin.write(json.dumps(spec))
            stdin.channel.shutdown_write()
            out = stdout.read().decode("utf-8", errors="replace") if isinstance(stdout.read(0), bytes) else stdout.read()
            err = stderr.read().decode("utf-8", errors="replace") if isinstance(stderr.read(0), bytes) else stderr.read()
            rc = stdout.channel.recv_exit_status()
            if rc:
                raise RuntimeError(f"REMOTE_EXECUTION_FAILED:rc={rc}:{str(err)[-240:]}")
            result = json.loads(out)
        finally:
            client.close()
        if str(result.get("node") or "").casefold() != expected_node.casefold():
            raise RuntimeError("REMOTE_NODE_MISMATCH")
        return result

    def _verify(self, spec: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
        from .distributed_worker_executor_a351 import digest, identity
        if not result.get("ok") or result.get("job_id") != identity(spec) or result.get("op") != spec.get("op"):
            raise ValueError("RESULT_CONTRACT_FAILED")
        if result.get("paid") is not False or result.get("gpu") is not False:
            raise ValueError("RESULT_RESOURCE_CONTRACT_FAILED")
        output = str(result.get("output") or "")
        if spec.get("op") in {"tts_local", "tts_health"}:
            if result.get("ok") is not True or result.get("model") != "pt_BR-faber-medium.onnx":
                raise ValueError("TTS_RESULT_MODEL_CONTRACT")
            if spec["op"] == "tts_health" and output:
                raise ValueError("TTS_HEALTH_UNEXPECTED_ARTIFACT")
            if spec["op"] == "tts_local":
                expected = f"compute_jobs/{identity(spec)}/speech.wav"
                if output.replace(chr(92), "/") != expected:
                    raise ValueError("TTS_RESULT_ARTIFACT_REQUIRED")
                if type(result.get("characters")) is not int or result["characters"] != len(spec["text"]):
                    raise ValueError("TTS_RESULT_CHARACTER_COUNT")
                if type(result.get("bytes")) is not int or not 44 <= result["bytes"] <= 64 * 1024 * 1024:
                    raise ValueError("TTS_RESULT_SIZE_CONTRACT")
        if output:
            share_root = self.share.resolve()
            path = (share_root / Path(output.replace("/", "\\"))).resolve()
            if not path.is_relative_to(share_root):
                raise ValueError("RESULT_ARTIFACT_PATH_OUTSIDE_SHARE")
            if not path.is_file() or digest(path) != result.get("sha256") or path.stat().st_size != result.get("bytes"):
                raise ValueError("RESULT_ARTIFACT_FAILED")
            if spec.get("op") == "tts_local":
                import wave
                try:
                    with wave.open(str(path), "rb") as wav:
                        frames, rate = wav.getnframes(), wav.getframerate()
                        if (wav.getnchannels() not in (1, 2) or wav.getsampwidth() != 2
                                or frames <= 0 or rate <= 0 or frames / rate > 180):
                            raise ValueError("TTS_RESULT_WAV_CONTRACT")
                        # Read in bounded blocks; detect truncated data without
                        # retaining the entire waveform in principal memory.
                        remaining = frames
                        frame_size = wav.getnchannels() * wav.getsampwidth()
                        while remaining:
                            size = min(remaining, 16384)
                            if len(wav.readframes(size)) != size * frame_size:
                                raise ValueError("TTS_RESULT_WAV_TRUNCATED")
                            remaining -= size
                except (wave.Error, EOFError) as exc:
                    raise ValueError("TTS_RESULT_WAV_INVALID") from exc
        return result

    def execute(self, spec: dict[str, Any], *, allow_local_fallback: bool = False) -> dict[str, Any]:
        from .distributed_worker_executor_a351 import validate
        from .worker_offload_policy import execute_guarded

        validate(spec)
        return execute_guarded(self, spec, allow_local_fallback=allow_local_fallback)
