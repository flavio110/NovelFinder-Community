from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from novelfinder.services.consistency_fabric import write_state_json
import hashlib
import json
import math
import os
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any

NCI_VERSION = "0.9.11.4-r7.2.3.39-neural-cast-intelligence"


@dataclass
class Evidence:
    speaker_id: str
    source: str
    confidence: float
    start: float = 0.0
    end: float = 0.0
    gender: str = "unknown"
    embedding_key: str = ""
    face_id: str = ""
    overlap: bool = False


def _norm_confidence(value: Any) -> float:
    try:
        return max(0.0, min(1.0, float(value)))
    except Exception:
        return 0.0


def _stable_id(prefix: str, *parts: str) -> str:
    blob = "|".join(str(x or "") for x in parts)
    return f"{prefix}_{hashlib.sha256(blob.encode('utf-8', errors='replace')).hexdigest()[:12]}"


def _weighted_vote(evidence: list[Evidence]) -> tuple[str, float, dict[str, float]]:
    weights = {
        "pyannote": 1.00,
        "pyannote_community_1": 1.00,
        "sortformer": 0.96,
        "speechbrain_ecapa": 0.90,
        "acoustic": 0.58,
        "face_audio": 0.88,
        "memory": 0.94,
        "context": 0.48,
    }
    scores: dict[str, float] = {}
    total = 0.0
    for item in evidence:
        sid = str(item.speaker_id or "").strip()
        if not sid:
            continue
        weight = weights.get(str(item.source or "").casefold(), 0.50)
        score = weight * _norm_confidence(item.confidence)
        scores[sid] = scores.get(sid, 0.0) + score
        total += score
    if not scores or total <= 0:
        return "", 0.0, scores
    winner = max(scores, key=scores.get)
    confidence = scores[winner] / max(total, 1e-9)
    # Agreement bonus when multiple independent sources vote the same way.
    agreeing_sources = {
        str(item.source or "")
        for item in evidence
        if str(item.speaker_id or "") == winner and _norm_confidence(item.confidence) >= 0.45
    }
    if len(agreeing_sources) >= 2:
        confidence = min(1.0, confidence + 0.12)
    if len(agreeing_sources) >= 3:
        confidence = min(1.0, confidence + 0.08)
    return winner, confidence, scores


def fuse_segment_identity(
    *,
    segment_id: str,
    start: float,
    end: float,
    evidence: list[dict[str, Any]],
    review_threshold: float = 0.5,
) -> dict[str, Any]:
    parsed = []
    for raw in evidence:
        parsed.append(
            Evidence(
                speaker_id=str(raw.get("speaker_id") or raw.get("speaker") or ""),
                source=str(raw.get("source") or "unknown"),
                confidence=_norm_confidence(raw.get("confidence", 0.0)),
                start=float(raw.get("start") or start or 0.0),
                end=float(raw.get("end") or end or 0.0),
                gender=str(raw.get("gender") or "unknown"),
                embedding_key=str(raw.get("embedding_key") or ""),
                face_id=str(raw.get("face_id") or ""),
                overlap=bool(raw.get("overlap")),
            )
        )
    winner, confidence, scores = _weighted_vote(parsed)
    genders: dict[str, float] = {}
    for item in parsed:
        g = str(item.gender or "unknown").casefold()
        if g not in {"male", "female"}:
            continue
        genders[g] = genders.get(g, 0.0) + _norm_confidence(item.confidence)
    gender = max(genders, key=genders.get) if genders else "unknown"
    overlap = any(item.overlap for item in parsed)
    return {
        "version": NCI_VERSION,
        "segment_id": str(segment_id),
        "start": float(start),
        "end": float(end),
        "speaker_id": winner,
        "speaker_confidence": round(float(confidence), 4),
        "gender": gender,
        "overlap": overlap,
        "review_required": bool(not winner or confidence < review_threshold),
        "scores": {k: round(v, 4) for k, v in scores.items()},
        "evidence": [asdict(item) for item in parsed],
    }


class CastMemory:
    """Persistent cross-episode cast memory with no raw audio storage."""

    def __init__(self, root: Path | str):
        self.root = Path(root)
        self.path = self.root / "data" / "voice_memory" / "neural_cast_memory.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def load(self) -> dict[str, Any]:
        if not self.path.is_file():
            return {"version": NCI_VERSION, "characters": {}}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError
            data.setdefault("characters", {})
            return data
        except Exception:
            return {"version": NCI_VERSION, "characters": {}}

    def save(self, data: dict[str, Any]) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)

    def remember(
        self,
        *,
        character_id: str,
        display_name: str = "",
        speaker_fingerprint: str = "",
        gender: str = "unknown",
        pt_voice: str = "",
        en_voice: str = "",
        confidence: float = 0.0,
    ) -> None:
        data = self.load()
        chars = data.setdefault("characters", {})
        key = str(character_id or "").strip() or _stable_id("character", speaker_fingerprint, display_name)
        old = dict(chars.get(key) or {})
        old.update(
            {
                "character_id": key,
                "display_name": display_name or old.get("display_name", ""),
                "speaker_fingerprint": speaker_fingerprint or old.get("speaker_fingerprint", ""),
                "gender": gender if gender != "unknown" else old.get("gender", "unknown"),
                "pt_voice": pt_voice or old.get("pt_voice", ""),
                "en_voice": en_voice or old.get("en_voice", ""),
                "confidence": max(_norm_confidence(confidence), _norm_confidence(old.get("confidence", 0))),
            }
        )
        chars[key] = old
        data["version"] = NCI_VERSION
        self.save(data)

    def lookup(self, *, speaker_fingerprint: str = "", display_name: str = "") -> dict[str, Any] | None:
        data = self.load()
        best = None
        best_score = -1.0
        name = str(display_name or "").strip().casefold()
        fingerprint = str(speaker_fingerprint or "").strip()
        for item in (data.get("characters") or {}).values():
            score = 0.0
            if fingerprint and fingerprint == str(item.get("speaker_fingerprint") or ""):
                score += 0.85
            if name and name == str(item.get("display_name") or "").strip().casefold():
                score += 0.55
            if score > best_score:
                best = item
                best_score = score
        if best_score >= 0.50:
            result = dict(best)
            result["memory_match_confidence"] = min(1.0, best_score)
            return result
        return None


def build_cast_report(
    *,
    project_root: Path | str,
    segment_results: list[dict[str, Any]],
    engine_status: dict[str, Any],
) -> dict[str, Any]:
    speakers: dict[str, dict[str, Any]] = {}
    low_confidence = 0
    overlap_segments = 0
    for item in segment_results:
        sid = str(item.get("speaker_id") or "")
        if not sid:
            low_confidence += 1
            continue
        row = speakers.setdefault(
            sid,
            {
                "speaker_id": sid,
                "segments": 0,
                "confidence_sum": 0.0,
                "gender_votes": {"male": 0, "female": 0, "unknown": 0},
            },
        )
        row["segments"] += 1
        row["confidence_sum"] += float(item.get("speaker_confidence") or 0.0)
        gender = str(item.get("gender") or "unknown")
        row["gender_votes"][gender if gender in row["gender_votes"] else "unknown"] += 1
        if item.get("review_required"):
            low_confidence += 1
        if item.get("overlap"):
            overlap_segments += 1

    for row in speakers.values():
        count = max(1, int(row["segments"]))
        row["confidence"] = round(row["confidence_sum"] / count, 4)
        row["gender"] = max(row["gender_votes"], key=row["gender_votes"].get)
        row.pop("confidence_sum", None)

    report = {
        "version": NCI_VERSION,
        "engine_status": engine_status,
        "speaker_count": len(speakers),
        "low_confidence_segments": low_confidence,
        "overlap_segments": overlap_segments,
        "speakers": sorted(speakers.values(), key=lambda x: (-x["segments"], x["speaker_id"])),
    }
    root = Path(project_root)
    out = root / "data" / "diagnostics" / "neural_cast_intelligence.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    write_state_json(
        out,
        report,
        domain='neural_cast_intelligence',
        critical=False,
    )
    return report
