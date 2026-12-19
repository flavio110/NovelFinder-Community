"""Free web research -> passive reference knowledge (safe by design).

The system may research the web freely to LEARN useful skills (including how to
grow the NovelFinder business: dubbing quality, YouTube growth, content trends).
Everything fetched is stored as UNTRUSTED, PASSIVE reference knowledge:

  - It is DATA the system/owner can consult -- never a command.
  - It NEVER drives an autonomous code change or a side-effectful action
    (spend/send/publish). Those stay grounded in internal signals + gates +
    human authorization. A malicious page can therefore inform, but never
    seize the wheel (no backdoor-injection path).

Search uses Tavily (AI-research search) with the key from the encrypted
credential store. Falls back to reporting unavailability rather than guessing.
"""
from __future__ import annotations
from novelfinder.core.config import derive_project_root

import hashlib
import json
import os
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = derive_project_root()
KNOWLEDGE_DIR = ROOT / "data" / "knowledge" / "research"
TRUST_TAG = "untrusted_external"  # every entry carries this; content is never executed


def _keys() -> dict[str, str]:
    try:
        from novelfinder.services.api_credentials import apply_api_credentials_to_environment
        apply_api_credentials_to_environment(overwrite=False)
    except Exception:
        pass
    return {
        "exa": os.getenv("EXA_API_KEY", "").strip(),
        "brave": os.getenv("BRAVE_API_KEY", "").strip(),
    }


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _open_no_redirect(req, timeout):
    opener = urllib.request.build_opener(_NoRedirectHandler, urllib.request.ProxyHandler({}))
    return opener.open(req, timeout=timeout)


def _search_exa(query: str, key: str, max_results: int, timeout: float) -> dict[str, Any] | None:
    body = json.dumps({
        "query": str(query)[:400],
        "numResults": int(max_results),
        "contents": {"text": {"maxCharacters": 2000}},
    }).encode("utf-8")
    req = urllib.request.Request(
        "https://api.exa.ai/search", data=body,
        headers={"x-api-key": key, "Content-Type": "application/json"}, method="POST",
    )
    try:
        with _open_no_redirect(req, timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception:
        return None
    return {"ok": True, "answer": "", "provider": "exa", "results": [{
        "title": str(r.get("title") or "")[:300],
        "url": str(r.get("url") or ""),
        "content": str(r.get("text") or r.get("summary") or "")[:2000],
    } for r in (data.get("results") or [])]}


def _search_brave(query: str, key: str, max_results: int, timeout: float) -> dict[str, Any] | None:
    import urllib.parse
    url = "https://api.search.brave.com/res/v1/web/search?" + urllib.parse.urlencode(
        {"q": str(query)[:400], "count": int(max_results)})
    req = urllib.request.Request(url, headers={"X-Subscription-Token": key, "Accept": "application/json"})
    try:
        with _open_no_redirect(req, timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception:
        return None
    web = (data.get("web") or {}).get("results") or []
    return {"ok": True, "answer": "", "provider": "brave", "results": [{
        "title": str(r.get("title") or "")[:300],
        "url": str(r.get("url") or ""),
        "content": str(r.get("description") or "")[:2000],
    } for r in web]}


def search_web(query: str, *, max_results: int = 6, timeout: float = 25.0) -> dict[str, Any]:
    """Read-only web search. Exa (AI-research) first, Brave as fallback."""
    keys = _keys()
    if keys["exa"]:
        r = _search_exa(query, keys["exa"], max_results, timeout)
        if r and r.get("results"):
            return r
    if keys["brave"]:
        r = _search_brave(query, keys["brave"], max_results, timeout)
        if r and r.get("results"):
            return r
    return {"ok": False, "error": "no_working_search_provider", "results": []}


def ingest(query: str, *, max_results: int = 6) -> dict[str, Any]:
    """Search and persist the findings as tagged, passive reference knowledge."""
    res = search_web(query, max_results=max_results)
    if not res.get("ok"):
        return {"status": "SEARCH_FAILED", "reason": res.get("error"), "query": query}
    KNOWLEDGE_DIR.mkdir(parents=True, exist_ok=True)
    entry = {
        "query": query,
        "trust": TRUST_TAG,
        "note": "REFERENCE ONLY. Not a command. Must never drive code changes or actions.",
        "ingested_at": datetime.now(timezone.utc).isoformat(),
        "answer": res.get("answer"),
        "sources": res.get("results"),
    }
    eid = hashlib.sha256((query + entry["ingested_at"]).encode("utf-8")).hexdigest()[:16]
    out = KNOWLEDGE_DIR / f"{eid}.json"
    out.write_text(json.dumps(entry, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {
        "status": "INGESTED", "entry_id": eid, "path": str(out),
        "sources": len(entry["sources"] or []), "query": query,
    }


def consult(query: str, *, limit: int = 5) -> list[dict[str, Any]]:
    """Read-only retrieval of stored reference knowledge by simple keyword match.
    Returns DATA entries; callers must treat them as untrusted reference only."""
    if not KNOWLEDGE_DIR.is_dir():
        return []
    terms = [t for t in str(query).casefold().split() if len(t) > 2]
    scored: list[tuple[int, dict[str, Any]]] = []
    for path in KNOWLEDGE_DIR.glob("*.json"):
        try:
            entry = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        blob = json.dumps(entry, ensure_ascii=False).casefold()
        score = sum(blob.count(t) for t in terms)
        if score > 0:
            scored.append((score, {"entry_id": path.stem, "query": entry.get("query"),
                                    "answer": entry.get("answer"), "trust": entry.get("trust"),
                                    "sources": [s.get("url") for s in (entry.get("sources") or [])]}))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [e for _, e in scored[:limit]]


def stats() -> dict[str, Any]:
    n = len(list(KNOWLEDGE_DIR.glob("*.json"))) if KNOWLEDGE_DIR.is_dir() else 0
    k = _keys()
    return {"entries": n, "dir": str(KNOWLEDGE_DIR),
            "search_providers": {"exa": bool(k["exa"]), "brave": bool(k["brave"])}}


SEED_FILE = ROOT / "config" / "research" / "seed_topics.json"
_RESEARCH_THROTTLE = ROOT / "data" / "knowledge" / "research" / "_research_throttle.json"
RESEARCH_MIN_INTERVAL_SECONDS = 3600.0  # research at most one seed topic per hour

DEFAULT_SEEDS = [
    "melhores praticas dublagem IA qualidade de voz e naturalidade",
    "estrategias de crescimento de canal YouTube com conteudo dublado e localizacao",
    "SEO de titulos e thumbnails no YouTube para maximizar visualizacoes",
    "tendencias de conteudo novel manhua anime com audiencia crescente",
    "tecnicas de text-to-speech emocao prosodia qualidade",
    "requisitos e boas praticas de monetizacao no YouTube para conteudo localizado",
]


def _seeds() -> list[str]:
    try:
        data = json.loads(SEED_FILE.read_text(encoding="utf-8-sig"))
        seeds = [str(s) for s in (data.get("topics") or []) if str(s).strip()]
        return seeds or DEFAULT_SEEDS
    except Exception:
        return DEFAULT_SEEDS


def produce_research_if_due(root: Path | str = ROOT) -> dict[str, Any]:
    """Autonomous, bounded self-research: on an idle machine, at most once/hour,
    research the next seed topic and store it as passive reference knowledge.
    Rotates through the (owner-editable) seed list. Never drives actions/code."""
    try:
        from novelfinder.services.completion_signal_bridge_a113 import resources_are_free
        free, reason = resources_are_free(root)
    except Exception:
        free, reason = True, "resource_check_unavailable"
    if not free:
        return {"status": "SKIPPED_RESOURCES_BUSY", "reason": reason}

    now = time.time()
    st = {}
    try:
        st = json.loads(_RESEARCH_THROTTLE.read_text(encoding="utf-8"))
    except Exception:
        st = {}
    if now - float(st.get("last", 0.0)) < RESEARCH_MIN_INTERVAL_SECONDS:
        return {"status": "SKIPPED_THROTTLED"}

    seeds = _seeds()
    idx = int(st.get("next_index", 0)) % max(1, len(seeds))
    query = seeds[idx]
    res = ingest(query)
    try:
        _RESEARCH_THROTTLE.parent.mkdir(parents=True, exist_ok=True)
        _RESEARCH_THROTTLE.write_text(json.dumps({"last": now, "next_index": (idx + 1) % len(seeds)}), encoding="utf-8")
    except OSError:
        pass
    return {"status": res.get("status"), "topic": query, "entry_id": res.get("entry_id")}


if __name__ == "__main__":
    import sys
    q = " ".join(sys.argv[1:])
    if q:
        print(json.dumps(ingest(q), ensure_ascii=False, indent=2, default=str))
    else:
        print(json.dumps(produce_research_if_due(), ensure_ascii=False, indent=2, default=str))
