from __future__ import annotations

import re
from typing import Any


def resolve_adaptations(result: dict[str, Any], sources: list[dict[str, Any]]) -> dict[str, Any]:
    adaptations: list[dict[str, Any]] = []
    seen: set[str] = set()
    for source in sources:
        if source.get("source_kind") != "adaptation":
            continue
        url = str(source.get("url") or "")
        if not url or url in seen: continue
        seen.add(url)
        title = str(source.get("title") or "")
        counts = [int(v) for v in re.findall(r"(?<!\d)(\d{1,4})\s*集", title)]
        kind = "short_drama" if "短剧" in title or counts else "video_adaptation"
        adaptations.append({
            "type": kind, "title": title, "url": url,
            "platform": source.get("domain"),
            "episode_count": max(counts) if counts else None,
            "official": bool(source.get("official")),
            "content_verified": bool(source.get("content_verified")),
        })
    output = {
        "novel_title": str((result.get("identification") or {}).get("original_name") or ""),
        "adaptation_count": len(adaptations),
        "adaptations": adaptations,
        "relationship": "not_confirmed" if not adaptations else "same_title_or_verified_alias",
        "chapters_and_episodes_separated": True,
    }
    result["adaptation_analysis"] = output
    return output
