"""Codex/local command interface for the NovelFinder media capability registry."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from novelfinder.services.local_media_capabilities import invoke_local_capability, registry_status


def _load_payload(*, inline: str = "{}", payload_file: str = "") -> dict:
    if payload_file:
        raw = Path(payload_file).read_text(encoding="utf-8-sig")
    elif inline == "-":
        raw = sys.stdin.read()
    else:
        raw = inline
    value = json.loads(raw or "{}")
    if not isinstance(value, dict):
        raise ValueError("payload_must_be_json_object")
    return value


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("status", "run"))
    parser.add_argument("capability", nargs="?")
    parser.add_argument("--payload", default="{}", help="JSON inline; use - to read stdin")
    parser.add_argument("--payload-file", default="", help="Path to a UTF-8 JSON object file")
    args = parser.parse_args()
    if args.command == "status":
        value = registry_status()
    else:
        if not args.capability:
            parser.error("run requires a capability")
        value = invoke_local_capability(args.capability, _load_payload(inline=args.payload, payload_file=args.payload_file))
    print(json.dumps(value, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
