from __future__ import annotations
import json
from pathlib import Path
from novelfinder.services.local_media_capabilities import registry_status


def build_summary(caps: dict) -> dict:
    keys = ("omniroute", "codex_local", "worker", "internet", "hermes")
    summary = {k: {"ready": bool((caps.get(k) or {}).get("ready")), "engine": (caps.get(k) or {}).get("engine")} for k in keys}
    omni = caps.get("omniroute") or {}
    summary["omniroute"]["service_running"] = bool(omni.get("service_running"))
    summary["omniroute"]["verified_ready"] = bool(omni.get("verified_ready"))
    summary["omniroute"]["ready"] = bool(summary["omniroute"]["ready"] and summary["omniroute"]["service_running"] and summary["omniroute"]["verified_ready"])
    return summary


def main() -> int:
    caps = registry_status().get("capabilities", {})
    keys = ("omniroute", "codex_local", "worker", "internet", "hermes")
    summary = {k: {"ready": bool((caps.get(k) or {}).get("ready")), "engine": (caps.get(k) or {}).get("engine")} for k in keys}
    ok = all(summary[k]["ready"] for k in ("omniroute", "codex_local", "worker"))
    print(json.dumps({"ok": ok, "components": summary}, ensure_ascii=True, indent=2))
    return 0 if ok else 1

if __name__ == "__main__":
    raise SystemExit(main())
