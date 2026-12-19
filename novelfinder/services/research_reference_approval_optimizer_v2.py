from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
import hashlib, json, time
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlparse

VERSION = "1.2-optimization-7-research-reference-approval"

def source_record(*, title: str, url: str, source: str="", published_at: str="",
                  retrieved_at: float | None=None, extract: str="", confidence: float=0.0,
                  source_type: str="web") -> dict[str, Any]:
    return {
        "title": str(title).strip(),
        "url": str(url).strip(),
        "source": str(source).strip(),
        "published_at": str(published_at).strip(),
        "retrieved_at": float(retrieved_at or time.time()),
        "extract": str(extract).strip()[:3000],
        "confidence": round(max(0.0, min(1.0, float(confidence))), 4),
        "source_type": str(source_type).strip().casefold() or "web",
    }

def valid_url(url: str) -> bool:
    try:
        u = urlparse(str(url or ""))
        return u.scheme in {"http", "https"} and bool(u.netloc)
    except Exception:
        return False

def source_quality(record: dict[str, Any]) -> dict[str, Any]:
    reasons = []
    score = float(record.get("confidence") or 0.0)
    url = str(record.get("url") or "")
    if not valid_url(url):
        reasons.append("invalid_url")
        score -= .35
    if not str(record.get("title") or "").strip():
        reasons.append("missing_title")
        score -= .10
    if not str(record.get("source") or "").strip():
        reasons.append("missing_source_name")
        score -= .08
    if not str(record.get("extract") or "").strip():
        reasons.append("missing_extract")
        score -= .10
    if record.get("source_type") in {"official", "primary"}:
        score += .10
    return {"score": round(max(0.0, min(1.0, score)), 4), "reasons": reasons}

def claim_fingerprint(claim: str, sources: Iterable[dict[str, Any]]) -> str:
    raw = {
        "claim": " ".join(str(claim or "").split()),
        "sources": sorted([
            {"url": str(x.get("url") or ""), "title": str(x.get("title") or "")}
            for x in sources
        ], key=lambda x: (x["url"], x["title"]))
    }
    return hashlib.sha256(json.dumps(raw, ensure_ascii=False, sort_keys=True).encode()).hexdigest()

def evidence_score(sources: Iterable[dict[str, Any]], *, min_sources: int=2) -> dict[str, Any]:
    rows = [dict(x) for x in sources]
    if not rows:
        return {"score": 0.0, "approved": False, "reasons": ["no_sources"], "sources": []}
    qualities = [source_quality(x) for x in rows]
    avg = sum(x["score"] for x in qualities) / len(qualities)
    independent_hosts = len({
        (urlparse(str(r.get("url") or "")).hostname or "").casefold()
        for r in rows if valid_url(str(r.get("url") or ""))
    })
    bonus = .08 if independent_hosts >= 2 else 0.0
    score = min(1.0, avg + bonus)
    reasons = []
    if len(rows) < min_sources:
        reasons.append("too_few_sources")
    if independent_hosts < 2 and len(rows) >= 2:
        reasons.append("sources_not_independent")
    if score < .70:
        reasons.append("evidence_score_low")
    return {
        "score": round(score, 4),
        "approved": not reasons,
        "reasons": reasons,
        "independent_hosts": independent_hosts,
        "sources": rows,
    }

def contradiction_check(claims: Iterable[dict[str, Any]]) -> dict[str, Any]:
    rows = [dict(x) for x in claims]
    groups: dict[str, list[dict[str, Any]]] = {}
    for x in rows:
        key = str(x.get("topic") or x.get("key") or "").strip().casefold()
        groups.setdefault(key, []).append(x)
    conflicts = []
    for key, items in groups.items():
        values = {str(x.get("value") or "").strip().casefold() for x in items if str(x.get("value") or "").strip()}
        if len(values) > 1:
            conflicts.append({"topic": key, "values": sorted(values), "items": items})
    return {"conflict": bool(conflicts), "conflicts": conflicts}

def approval_packet(*, claim: str, sources: list[dict[str, Any]], topic: str="",
                    proposed_value: str="", notes: str="") -> dict[str, Any]:
    ev = evidence_score(sources)
    return {
        "version": VERSION,
        "topic": str(topic),
        "claim": str(claim),
        "proposed_value": str(proposed_value),
        "notes": str(notes),
        "fingerprint": claim_fingerprint(claim, sources),
        "evidence": ev,
        "approved": False,
        "approval_reason": "",
        "approved_at": None,
    }

def approval_decision(packet: dict[str, Any], *, human_approved: bool=False,
                      conflict: bool=False) -> dict[str, Any]:
    out = dict(packet)
    ev = out.get("evidence") or {}
    if conflict:
        out["approved"] = False
        out["approval_reason"] = "conflicting_evidence"
        return out
    if not ev.get("approved"):
        out["approved"] = False
        out["approval_reason"] = "insufficient_evidence"
        return out
    if not human_approved:
        out["approved"] = False
        out["approval_reason"] = "awaiting_human_approval"
        return out
    out["approved"] = True
    out["approval_reason"] = "human_approved_with_evidence"
    out["approved_at"] = time.time()
    return out

def reference_links(packet: dict[str, Any]) -> list[dict[str, str]]:
    rows = []
    for i, src in enumerate((packet.get("evidence") or {}).get("sources") or [], 1):
        url = str(src.get("url") or "")
        if valid_url(url):
            rows.append({
                "label": str(src.get("title") or src.get("source") or f"Fonte {i}"),
                "url": url,
                "source": str(src.get("source") or ""),
            })
    return rows

def research_status(packets: Iterable[dict[str, Any]]) -> dict[str, Any]:
    rows = [dict(x) for x in packets]
    approved = sum(1 for x in rows if x.get("approved"))
    waiting = sum(1 for x in rows if x.get("approval_reason") == "awaiting_human_approval")
    blocked = len(rows) - approved - waiting
    return {
        "total": len(rows),
        "approved": approved,
        "waiting_human": waiting,
        "blocked": blocked,
        "complete": len(rows) > 0 and approved == len(rows),
    }

def save_packet(path: str | Path, packet: dict[str, Any]) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(packet, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    json.loads(tmp.read_text(encoding="utf-8"))
    tmp.replace(p)
    return p
