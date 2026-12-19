"""Isolated local Argos batch entry point used by the bounded translation caller."""
from __future__ import annotations

import json
import sys


def _emit(payload: dict[str, object]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> int:
    try:
        request = json.load(sys.stdin)
        from novelfinder.services.local_translation import translate_argos_batch

        def report_start(index: int) -> None:
            _emit({"type": "start", "index": index})

        def report_item(index: int, value: str) -> None:
            _emit({"type": "item", "index": index, "value": value})

        def report_error(index: int, error: Exception) -> None:
            _emit(
                {
                    "type": "item_error",
                    "index": index,
                    "error": f"{type(error).__name__}: {error}"[:300],
                }
            )

        values = translate_argos_batch(
            [str(value or "") for value in request.get("texts", [])],
            source_language=str(request.get("source_language") or ""),
            target_language=str(request.get("target_language") or ""),
            on_start=report_start,
            on_result=report_item,
            on_error=report_error,
        )
        _emit({"type": "complete", "ok": True, "values": values})
    except Exception as exc:
        _emit({"type": "failure", "ok": False, "error": f"{type(exc).__name__}: {exc}"[:500]})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
