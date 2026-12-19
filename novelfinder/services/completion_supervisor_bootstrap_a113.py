from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

VERSION = "A1.13.12.9.2-windows-atomic-json-bootstrap-hardening-1"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _token_sha256(token: str) -> str:
    raw = str(token or "").encode("utf-8", "replace")
    return hashlib.sha256(raw).hexdigest() if raw else ""


# WINDOWS_ATOMIC_JSON_BOOTSTRAP_A1131292: unique temp + replace retry + canonical direct-write fallback.
def _atomic_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    last_error: OSError | None = None
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        deadline = time.monotonic() + 12.0
        attempt = 0
        while time.monotonic() < deadline:
            try:
                os.replace(tmp_name, path)
                return
            except OSError as exc:
                last_error = exc
            try:
                with path.open("w", encoding="utf-8") as direct:
                    direct.write(text)
                    direct.flush()
                    os.fsync(direct.fileno())
                return
            except OSError as exc:
                last_error = exc
                try:
                    if path.exists():
                        os.chmod(path, 0o600)
                except OSError:
                    pass
            time.sleep(min(0.6, 0.04 * (2 ** min(attempt, 5))))
            attempt += 1
        if last_error is not None:
            raise last_error
        raise OSError("A1131292_ATOMIC_JSON_WRITE_FAILED")
    finally:
        try:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
        except OSError:
            pass


def _proof_path(root: Path) -> Path:
    return root / "data" / "diagnostics" / "a113_completion" / "supervisor_bootstrap.json"


def _write_proof(root: Path, phase: str, token_sha256: str, **extra: Any) -> None:
    payload = {
        "version": VERSION,
        "pid": os.getpid(),
        "root": str(root),
        "phase": phase,
        "startup_token_sha256": token_sha256,
        "at": utc_now(),
        "epoch": time.time(),
    }
    payload.update({k: v for k, v in extra.items() if v is not None})
    _atomic_json(_proof_path(root), payload)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="NovelFinder A1.13 supervisor bootstrap")
    ap.add_argument("--root", required=True)
    ap.add_argument("--loop", type=float, default=60.0)
    ap.add_argument("--auto", action="store_true")
    ap.add_argument("--startup-timeout", type=float, default=45.0)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args(argv)
    root = Path(str(args.root).strip().strip("\"'")).resolve()
    token = os.getenv("NOVELFINDER_A113_STARTUP_CHALLENGE", "")
    token_sha = _token_sha256(token)
    # The raw nonce is needed only during bootstrap; remove it from the long-
    # lived process environment immediately after capture. The supervisor
    # receives the in-memory value directly.
    os.environ.pop("NOVELFINDER_A113_STARTUP_CHALLENGE", None)
    require = os.getenv("NOVELFINDER_A113_REQUIRE_CHALLENGE", "").strip() == "1"
    if require and not token_sha:
        _write_proof(root, "BOOTSTRAP_ERROR", "", error_type="StartupChallengeMissing", error_sha256=_token_sha256("StartupChallengeMissing"))
        print("A113_BOOTSTRAP_ERROR=StartupChallengeMissing", flush=True)
        return 4
    _write_proof(root, "BOOTSTRAP_START", token_sha)
    try:
        from novelfinder.services import completion_supervisor_a113 as supervisor
        _write_proof(root, "IMPORT_OK", token_sha, supervisor_version=str(getattr(supervisor, "VERSION", "")))
        if args.self_test:
            print(json.dumps({"status": "PASS", "version": VERSION, "token_sha256": token_sha, "supervisor_version": str(getattr(supervisor, "VERSION", ""))}, ensure_ascii=False))
            return 0
        _write_proof(root, "RUN_LOOP_ENTER", token_sha, supervisor_version=str(getattr(supervisor, "VERSION", "")))
        rc = int(supervisor.run_loop(root, args.loop, args.auto, startup_token=token, startup_timeout=args.startup_timeout))
        _write_proof(root, "RUN_LOOP_EXIT", token_sha, returncode=rc)
        return rc
    except BaseException as exc:
        err_type = type(exc).__name__
        err_hash = hashlib.sha256(f"{err_type}:{exc}".encode("utf-8", "replace")).hexdigest()
        try:
            _write_proof(root, "BOOTSTRAP_ERROR", token_sha, error_type=err_type, error_sha256=err_hash)
        except Exception:
            pass
        print(f"A113_BOOTSTRAP_ERROR={err_type}:{err_hash}", flush=True)
        traceback.print_exc()
        return 5


if __name__ == "__main__":
    raise SystemExit(main())
