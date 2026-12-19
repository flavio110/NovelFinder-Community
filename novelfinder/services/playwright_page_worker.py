"""One-shot Playwright page acquisition for the bounded research-page runner."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from novelfinder.services import web_pages


def main() -> int:
    try:
        request = json.load(sys.stdin)
        url = str(request.get("url") or "")
        timeout = max(1, int(request.get("timeout") or 1))
        max_bytes = max(1, int(request.get("max_bytes") or 1))
        final_url, html_text, status = web_pages._playwright_html_worker(url, timeout)
        raw = str(html_text).encode("utf-8", errors="replace")[:max_bytes]
        json.dump(
            {
                "url": final_url,
                "html": raw.decode("utf-8", errors="ignore"),
                "status": int(status),
            },
            sys.stdout,
            ensure_ascii=False,
        )
        sys.stdout.flush()
        return 0
    except BaseException as exc:
        # Only the exception class is returned; page content and request URLs
        # must never leak into worker diagnostics.
        json.dump({"error": type(exc).__name__}, sys.stdout)
        sys.stdout.flush()
        return 1
    finally:
        state = getattr(web_pages._PLAYWRIGHT_LOCAL, "state", None)
        if isinstance(state, dict):
            web_pages._close_playwright_state(state)
            try:
                delattr(web_pages._PLAYWRIGHT_LOCAL, "state")
            except AttributeError:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
