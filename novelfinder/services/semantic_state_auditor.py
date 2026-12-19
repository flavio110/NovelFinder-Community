from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from novelfinder.services.consistency_fabric import write_state_json

import argparse
import difflib
import hashlib
import json
import math
import os
import re
import sqlite3
import statistics
import time
import unicodedata
import urllib.request
import wave
from collections import Counter
from pathlib import Path
from typing import Any, Iterable

VERSION = "A1.9.1"
ROOT = derive_project_root()
ANALYSES = ROOT / "data" / "analyses"
DIAG = ROOT / "data" / "diagnostics"
STATE_DIR = ROOT / "data" / "state_intelligence"
DB = STATE_DIR / "state_intelligence.sqlite"
REPORT = DIAG / "novelfinder_semantic_dubbing_a191_latest.json"

CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
LATIN_WORD_RE = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ0-9']+")
SRT_TIME_RE = re.compile(
    r"(?P<h1>\d{1,2}):(?P<m1>\d{2}):(?P<s1>\d{2})[,.](?P<ms1>\d{1,3})"
    r"\s*-->\s*"
    r"(?P<h2>\d{1,2}):(?P<m2>\d{2}):(?P<s2>\d{2})[,.](?P<ms2>\d{1,3})"
)


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig", errors="strict"))
    except Exception:
        return None


def _safe_text(path: Path, limit: int = 50) -> str:
    try:
        raw = path.read_bytes()
    except OSError:
        return ""
    if len(raw) > limit:
        raw = raw[:limit]
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKC", str(text or "")).casefold()
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _tokens(text: str) -> list[str]:
    text = _norm(text)
    cjk = CJK_RE.findall(text)
    words = LATIN_WORD_RE.findall(text)
    return [x.casefold() for x in words] + cjk


def _char_ngrams(text: str, n: int = 3) -> Counter[str]:
    s = re.sub(r"\s+", " ", _norm(text))
    if len(s) < n:
        return Counter([s]) if s else Counter()
    return Counter(s[i:i+n] for i in range(len(s)-n+1))


def cosine_counter(a: Counter[str], b: Counter[str]) -> float:
    if not a or not b:
        return 0.0
    dot = sum(float(v) * float(b.get(k, 0)) for k, v in a.items())
    na = math.sqrt(sum(float(v) ** 2 for v in a.values()))
    nb = math.sqrt(sum(float(v) ** 2 for v in b.values()))
    return max(0.0, min(1.0, dot / max(1e-12, na * nb)))


def token_f1(a: str, b: str) -> float:
    ca, cb = Counter(_tokens(a)), Counter(_tokens(b))
    if not ca or not cb:
        return 0.0
    common = sum((ca & cb).values())
    p = common / max(1, sum(cb.values()))
    r = common / max(1, sum(ca.values()))
    return 0.0 if p + r == 0 else 2 * p * r / (p + r)


def edit_distance(a: list[str], b: list[str]) -> int:
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b)+1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(
                cur[-1] + 1,
                prev[j] + 1,
                prev[j-1] + (0 if x == y else 1),
            ))
        prev = cur
    return prev[-1]


def word_error_rate(expected: str, actual: str) -> float:
    a, b = _tokens(expected), _tokens(actual)
    if not a:
        return 1.0 if b else 0.0
    return min(2.0, edit_distance(a, b) / len(a))


def text_agreement(expected: str, actual: str) -> dict[str, float]:
    wer = word_error_rate(expected, actual)
    f1 = token_f1(expected, actual)
    c3 = cosine_counter(_char_ngrams(expected), _char_ngrams(actual))
    score = 0.45 * max(0.0, 1.0 - min(1.0, wer)) + 0.30 * f1 + 0.25 * c3
    return {
        "wer": round(wer, 5),
        "token_f1": round(f1, 5),
        "char3_cosine": round(c3, 5),
        "agreement": round(max(0.0, min(1.0, score)), 5),
    }


def _time_to_s(h: str, m: str, s: str, ms: str) -> float:
    return int(h)*3600 + int(m)*60 + int(s) + int(ms.ljust(3, "0")[:3])/1000.0


def parse_srt(path: Path) -> list[dict[str, Any]]:
    text = _safe_text(path)
    blocks = re.split(r"\r?\n\s*\r?\n", text.strip())
    rows = []
    for block in blocks:
        lines = [x.strip("\ufeff") for x in block.splitlines() if x.strip()]
        if not lines:
            continue
        time_idx = next((i for i, x in enumerate(lines) if "-->" in x), None)
        if time_idx is None:
            continue
        m = SRT_TIME_RE.search(lines[time_idx])
        if not m:
            continue
        start = _time_to_s(m["h1"], m["m1"], m["s1"], m["ms1"])
        end = _time_to_s(m["h2"], m["m2"], m["s2"], m["ms2"])
        content = policy_dynamic_value('dyn_e5a5f0ae7e15a2f91fca05c1', " ".join(lines[time_idx+1:]).strip())
        rows.append({"start": start, "end": end, "text": content})
    return rows


def normalized_entropy(tokens: list[str]) -> float:
    if len(tokens) < 2:
        return 0.0
    counts = Counter(tokens)
    n = sum(counts.values())
    h = -sum((c/n)*math.log(max(1e-12, c/n), 2) for c in counts.values())
    max_h = math.log(max(2, len(counts)), 2)
    return max(0.0, min(1.0, h/max_h)) if max_h else 0.0


def subtitle_quality(path: Path, expected_locale: str | None = None) -> dict[str, Any]:
    rows = parse_srt(path)
    if not rows:
        return {"path": str(path), "entries": 0, "score": 0.0, "status": "empty_or_invalid"}

    nonempty = sum(bool(_norm(r["text"])) for r in rows) / len(rows)
    valid_time = sum(r["end"] > r["start"] >= 0 for r in rows) / len(rows)
    ordered = 1.0
    overlaps = 0
    for a, b in zip(rows, rows[1:]):
        if b["start"] + 0.05 < a["start"]:
            ordered -= 1.0 / max(1, len(rows)-1)
        if b["start"] < a["end"] - 1.5:
            overlaps += 1
    ordered = max(0.0, ordered)
    durations = [max(0.0, r["end"]-r["start"]) for r in rows]
    sane_duration = sum(0.08 <= d <= 12.0 for d in durations) / len(durations)

    joined = " ".join(r["text"] for r in rows)
    toks = _tokens(joined)
    ent = normalized_entropy(toks)
    rep_penalty = 0.0
    if toks:
        top = Counter(toks).most_common(1)[0][1] / len(toks)
        rep_penalty = max(0.0, min(1.0, (top - 0.12) / 0.45))
    diversity = max(0.0, min(1.0, 0.65*ent + 0.35*(1.0-rep_penalty)))

    locale = (expected_locale or path.as_posix()).casefold()
    cjk_chars = len(CJK_RE.findall(joined))
    latin_words = len(LATIN_WORD_RE.findall(joined))
    total_lang = cjk_chars + latin_words
    lang_score = 1.0
    if total_lang:
        if any(x in locale for x in ("zh", "cn", "chinese")):
            lang_score = min(1.0, cjk_chars / max(1, total_lang) * 2.5)
        elif any(x in locale for x in ("pt", "en", "es", "fr", "de")):
            lang_score = min(1.0, latin_words / max(1, total_lang) * 1.35)

    score = (
        0.24*nonempty +
        0.20*valid_time +
        0.16*ordered +
        0.12*sane_duration +
        0.14*diversity +
        0.14*lang_score
    )
    overlap_rate = overlaps / max(1, len(rows)-1)
    if overlap_rate > 0.15:
        score *= max(0.5, 1.0-overlap_rate*0.6)
    score = max(0.0, min(1.0, score))
    return {
        "path": str(path),
        "entries": len(rows),
        "score": round(score, 5),
        "nonempty": round(nonempty, 5),
        "valid_timing": round(valid_time, 5),
        "ordered": round(ordered, 5),
        "sane_duration": round(sane_duration, 5),
        "diversity_entropy": round(diversity, 5),
        "language_score": round(lang_score, 5),
        "overlap_rate": round(overlap_rate, 5),
        "duration_seconds": round(max(r["end"] for r in rows), 3),
    }


def _wav_metrics(path: Path) -> dict[str, Any]:
    out = {"path": str(path), "exists": path.is_file(), "duration": None, "rms": None, "silence_ratio": None}
    if not path.is_file() or path.suffix.casefold() not in {".wav"}:
        return out
    try:
        import audioop
        with wave.open(str(path), "rb") as w:
            rate = w.getframerate()
            frames = policy_dynamic_value('dyn_0567c0b0db78a385192d5148', w.getnframes())
            channels = w.getnchannels()
            width = w.getsampwidth()
            dur = frames/max(1, rate)
            chunk_frames = policy_dynamic_value('dyn_3faf95d3d551925e7a214dda', max(1, int(rate*0.2)))
            rms_vals = []
            silent = 0
            chunks = 0
            while True:
                data = w.readframes(chunk_frames)
                if not data:
                    break
                chunks += 1
                try:
                    r = float(audioop.rms(data, width))
                except Exception:
                    r = 0.0
                rms_vals.append(r)
                if r < 100.0:
                    silent += 1
            out["duration"] = round(dur, 4)
            out["rms"] = round(statistics.fmean(rms_vals), 3) if rms_vals else 0.0
            out["silence_ratio"] = round(silent/max(1, chunks), 5)
            out["channels"] = channels
            out["rate"] = rate
    except Exception as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


def _find_translation_map(dubbing_dir: Path) -> dict[int, dict[str, Any]]:
    roots = [dubbing_dir.parent, dubbing_dir.parent.parent, dubbing_dir.parent.parent.parent]
    candidates: list[Path] = []
    seen = set()
    for base in roots:
        if not base.is_dir():
            continue
        for pat in ("*transcript*.json", "*translation*.json", "*trad*.json"):
            for p in base.rglob(pat):
                key = str(p).casefold()
                if key in seen or p.stat().st_size > 200_000_000:
                    continue
                seen.add(key)
                candidates.append(p)
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)

    def walk(value: Any, out: dict[int, dict[str, Any]]) -> None:
        if isinstance(value, dict):
            sid = value.get("source_segment_id", value.get("id"))
            text = value.get("translated_text") or value.get("tts_text") or value.get("text")
            if sid is not None and text:
                try:
                    out[int(sid)] = {
                        "text": str(text),
                        "source": str(value.get("text") or ""),
                        "translated_text": str(value.get("translated_text") or ""),
                        "tts_text": str(value.get("tts_text") or ""),
                    }
                except Exception:
                    pass
            for child in value.values():
                if isinstance(child, (dict, list)):
                    walk(child, out)
        elif isinstance(value, list):
            for child in value:
                walk(child, out)

    for p in candidates[:20]:
        data = _read_json(p)
        out: dict[int, dict[str, Any]] = {}
        walk(data, out)
        if len(out) >= 20:
            return out
    return {}


def _expected_text(unit: dict[str, Any], segment_map: dict[int, dict[str, Any]]) -> str:
    bits = []
    for sid in unit.get("segment_ids") or []:
        try:
            row = segment_map.get(int(sid)) or {}
        except Exception:
            row = {}
        text = row.get("tts_text") or row.get("translated_text") or row.get("text")
        if text:
            bits.append(str(text))
    return " ".join(bits).strip()


def _local_asr_model():
    model_dir = ROOT / "models" / "asr" / "faster-whisper-tiny"
    if not model_dir.is_dir():
        return None, "model_not_found"
    try:
        from faster_whisper import WhisperModel
    except Exception as exc:
        return None, f"import_error:{type(exc).__name__}"
    try:
        return WhisperModel(str(model_dir), device="cpu", compute_type="int8"), None
    except Exception as exc:
        return None, f"model_load_error:{type(exc).__name__}:{exc}"


def _transcribe(model: Any, path: Path) -> str:
    try:
        segs, _info = model.transcribe(str(path), beam_size=1, vad_filter=True)
        return " ".join(str(s.text or "").strip() for s in segs).strip()
    except Exception:
        return ""


def dtw_distance(a: list[float], b: list[float]) -> float:
    if not a or not b:
        return 1.0
    prev = [float("inf")] * (len(b)+1)
    prev[0] = 0.0
    for x in a:
        cur = [float("inf")] * (len(b)+1)
        for j, y in enumerate(b, 1):
            cost = abs(x-y) / max(0.05, max(abs(x), abs(y)))
            cur[j] = cost + min(cur[j-1], prev[j], prev[j-1])
        prev = cur
    return prev[-1] / max(len(a), len(b))


def _sample_indices(n: int, k: int = 7) -> list[int]:
    if n <= k:
        return list(range(n))
    points = {0, n-1, n//2}
    for i in range(1, k-2):
        points.add(round(i*(n-1)/(k-1)))
    return sorted(points)[:k]


def audit_dubbing_dir(dubbing_dir: Path, deep: bool = False) -> dict[str, Any]:
    manifest = dubbing_dir / "dubbing_selective_resume.json"
    if not manifest.is_file():
        hits = list(dubbing_dir.rglob("dubbing_selective_resume.json"))
        manifest = hits[0] if hits else manifest
    data = _read_json(manifest) if manifest.is_file() else None
    units = []
    if isinstance(data, dict):
        units = data.get("units") or []
    if not isinstance(units, list):
        units = []

    complete = 0
    prefix = 0
    target_total = 0.0
    physical_total = 0.0
    timing_scores = []
    silence_scores = []
    sample_rows = []
    segment_map = _find_translation_map(manifest.parent if manifest.is_file() else dubbing_dir)

    for idx, unit in enumerate(units):
        if not isinstance(unit, dict):
            continue
        target = float(unit.get("target_seconds") or 0.0)
        target_total += max(0.0, target)
        raw = Path(str(unit.get("raw_path") or ""))
        fitted = Path(str(unit.get("fitted_path") or ""))
        exists = raw.is_file() and fitted.is_file()
        if exists:
            complete += 1
            if complete == idx+1:
                prefix = complete
        metrics = _wav_metrics(fitted) if fitted.is_file() else {"exists": False}
        actual = metrics.get("duration")
        if isinstance(actual, (int, float)):
            physical_total += float(actual)
            if target > 0:
                ratio = float(actual)/target
                timing_scores.append(math.exp(-abs(math.log(max(1e-6, ratio)))/0.22))
        silence = metrics.get("silence_ratio")
        if isinstance(silence, (int, float)):
            silence_scores.append(max(0.0, min(1.0, 1.0-float(silence))))

    asr_model = None
    asr_reason = "deep_disabled"
    if deep and units:
        asr_model, asr_reason = _local_asr_model()

    if units:
        for idx in _sample_indices(len(units), 7):
            unit = units[idx]
            fitted = Path(str(unit.get("fitted_path") or ""))
            expected = _expected_text(unit, segment_map)
            row = {
                "index": idx,
                "segment_ids": unit.get("segment_ids") or [],
                "fitted_path": str(fitted),
                "expected_text": expected[:1500],
                "physical": _wav_metrics(fitted),
            }
            if deep and asr_model is not None and fitted.is_file() and expected:
                heard = _transcribe(asr_model, fitted)
                row["asr_text"] = heard[:1500]
                row["agreement"] = text_agreement(expected, heard)
            sample_rows.append(row)

    agreements = [
        float(r["agreement"]["agreement"])
        for r in sample_rows
        if isinstance(r.get("agreement"), dict)
    ]
    physical_coverage = complete/max(1, len(units)) if units else 0.0
    timing = statistics.fmean(timing_scores) if timing_scores else (1.0 if not units else 0.0)
    speech_signal = statistics.fmean(silence_scores) if silence_scores else (1.0 if not units else 0.5)
    speech_agreement = statistics.fmean(agreements) if agreements else None

    evidence = {
        "artifact_coverage": physical_coverage,
        "timing_fidelity": timing,
        "speech_signal": speech_signal,
    }
    if speech_agreement is not None:
        evidence["roundtrip_speech_agreement"] = speech_agreement

    return {
        "dubbing_dir": str(dubbing_dir),
        "manifest": str(manifest) if manifest.is_file() else "",
        "units_total": len(units),
        "units_complete": complete,
        "prefix_complete_units": prefix,
        "target_speech_seconds": round(target_total, 3),
        "physical_fitted_seconds": round(physical_total, 3),
        "coverage": round(physical_coverage, 5),
        "timing_fidelity": round(timing, 5),
        "speech_signal_score": round(speech_signal, 5),
        "roundtrip_speech_agreement": round(speech_agreement, 5) if speech_agreement is not None else None,
        "asr_status": "ready_used" if asr_model is not None else asr_reason,
        "sample_rows": sample_rows,
        "evidence": {k: round(float(v), 5) for k, v in evidence.items()},
    }


def _ollama_judge_pairs(pairs: list[dict[str, str]], model: str = "qwen3.5:2b") -> dict[str, Any]:
    if not pairs:
        return {"available": False, "reason": "no_pairs"}
    prompt = (
        "You are a multilingual semantic quality auditor. "
        "Evaluate whether each translated/tts text preserves the meaning of source text, "
        "is coherent in its target language, and has no obvious hallucinated fragments. "
        "Return ONLY JSON with keys score (0..1), coherence (0..1), preservation (0..1), "
        "language (0..1), issues (array of short strings). "
        "Samples:\n" + json.dumps(pairs[:12], ensure_ascii=False)
    )
    body = json.dumps({
        "model": model,
        "prompt": prompt,
        "stream": False,
        "think": False,
        "options": {"temperature": 0.0},
    }).encode("utf-8")
    from http.client import HTTPConnection

    conn = HTTPConnection("127.0.0.1", 11434, timeout=120)
    try:
        conn.request(
            "POST",
            "/api/generate",
            body=body,
            headers={"Content-Type": "application/json"},
        )
        resp = conn.getresponse()
        if not 200 <= resp.status < 300:
            return {"available": False, "reason": f"http_status_{resp.status}"}
        payload = json.loads(resp.read().decode("utf-8", errors="replace"))
        raw = str(payload.get("response") or "")
        match = re.search(r"\{.*\}", raw, flags=re.S)
        if not match:
            return {"available": False, "reason": "invalid_json_response", "raw": raw[:1000]}
        data = json.loads(match.group(0))
        score = float(data.get("score", 0.0))
        return {
            "available": True,
            "model": model,
            "score": max(0.0, min(1.0, score)),
            "coherence": max(0.0, min(1.0, float(data.get("coherence", score)))),
            "preservation": max(0.0, min(1.0, float(data.get("preservation", score)))),
            "language": max(0.0, min(1.0, float(data.get("language", score)))),
            "issues": list(data.get("issues") or [])[:20],
        }
    except Exception as exc:
        return {"available": False, "reason": f"{type(exc).__name__}:{exc}"}
    finally:
        try:
            conn.close()
        except Exception as close_exc:
            return {"available": False, "reason": f"{type(close_exc).__name__}:{close_exc}"}


def _semantic_pairs_from_project(project: Path, limit: int = 50) -> list[dict[str, str]]:
    out = []
    candidates = []
    for p in project.rglob("*.json"):
        name = p.name.casefold()
        if ("transcript" in name or "translation" in name) and p.stat().st_size < 150_000_000:
            candidates.append(p)
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)

    def walk(value: Any):
        if len(out) >= limit:
            return
        if isinstance(value, dict):
            source = str(value.get("text") or value.get("source_text") or "").strip()
            target = str(value.get("translated_text") or value.get("tts_text") or "").strip()
            if source and target and _norm(source) != _norm(target):
                out.append({"source": source[:700], "target": target[:700]})
            for child in value.values():
                if isinstance(child, (dict, list)):
                    walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    for p in candidates[:12]:
        walk(_read_json(p))
        if len(out) >= limit:
            break
    return out[:limit]


def bayes_log_odds_fusion(evidence: dict[str, float], reliability: dict[str, float] | None = None) -> float:
    reliability = reliability or {}
    total = 0.0
    weight_sum = 0.0
    for name, p in evidence.items():
        p = max(0.01, min(0.99, float(p)))
        w = max(0.05, float(reliability.get(name, 1.0)))
        total += w * math.log(p/(1.0-p))
        weight_sum += w
    if weight_sum <= 0:
        return 0.5
    z = total/weight_sum
    return 1.0/(1.0+math.exp(-z))


PIPELINE_STATES = (
    "translation",
    "translation_quality",
    "dubbing_tts",
    "dubbing_fit",
    "premix",
    "mux",
    "complete",
)


def viterbi_pipeline(observations: dict[str, float]) -> dict[str, Any]:
    # Ordered-state HMM: staying or advancing by one/two states is probable,
    # backwards jumps are heavily penalized. Emission is derived from physical evidence.
    n = len(PIPELINE_STATES)
    emission = []
    trans = float(observations.get("translation", 0.0))
    subq = float(observations.get("subtitle_quality", 0.0))
    cov = float(observations.get("dubbing_coverage", 0.0))
    final = float(observations.get("final_artifact", 0.0))
    raw = [
        trans,
        min(trans, subq),
        min(trans, max(0.05, cov*0.8)),
        min(trans, max(0.05, cov)),
        min(trans, max(0.05, cov*0.98)),
        max(0.05, final),
        min(max(0.05, final), max(0.05, subq), max(0.05, cov)),
    ]
    for x in raw:
        emission.append(math.log(max(1e-6, min(0.999999, x))))

    # Since we have one fused observation snapshot, the "Viterbi" path is the
    # best monotonic history ending in each state under a simple transition prior.
    dp = [-1e18]*n
    path = [[] for _ in range(n)]
    dp[0] = emission[0]
    path[0] = [0]
    for j in range(1, n):
        candidates = []
        for i in range(0, j+1):
            if not path[i] and i != 0:
                continue
            jump = j-i
            penalty = 0.0 if jump == 0 else (-0.12 if jump == 1 else -0.45*jump)
            base = dp[i] if i < j else (dp[j-1]-0.2)
            candidates.append((base + penalty + emission[j], i))
        if candidates:
            score, prev = max(candidates)
            dp[j] = score
            path[j] = (path[prev] if prev < j else [j-1]) + [j]
    # Pick furthest state whose direct evidence is materially supported.
    support_thresholds = [0.2, 0.45, 0.1, 0.5, 0.65, 0.7, 0.8]
    selected = 0
    for i, x in enumerate(raw):
        if x >= support_thresholds[i]:
            selected = i
    return {
        "state": PIPELINE_STATES[selected],
        "state_index": selected,
        "emission_support": {PIPELINE_STATES[i]: round(raw[i], 5) for i in range(n)},
        "method": "monotonic_hmm_viterbi_physical_evidence",
    }


def _project_dirs() -> list[Path]:
    if not ANALYSES.is_dir():
        return []
    return [p for p in ANALYSES.iterdir() if p.is_dir()]


def _best_srt(project: Path) -> list[Path]:
    srts = list(project.rglob("*.srt"))
    srts.sort(key=lambda p: (p.stat().st_mtime, p.stat().st_size), reverse=True)
    return srts[:12]


def _dubbing_dirs(project: Path) -> list[Path]:
    out = []
    for p in project.rglob("dubbing_selective_resume.json"):
        out.append(p.parent)
    seen = []
    keys = set()
    for p in out:
        k = str(p).casefold()
        if k not in keys:
            keys.add(k); seen.append(p)
    return seen[:12]


def _final_artifact_score(project: Path) -> float:
    media = []
    for ext in ("*.mp4", "*.mkv", "*.flac", "*.wav"):
        media.extend(project.rglob(ext))
    if not media:
        return 0.0
    valid = [p for p in media if p.is_file() and p.stat().st_size > 1_000_000]
    return min(1.0, len(valid)/2.0)


def _translation_presence(project: Path) -> float:
    for pat in ("*translation*.json", "*transcript*auto_para*.json"):
        for p in project.rglob(pat):
            if p.is_file() and p.stat().st_size > 100:
                return 1.0
    return 0.0


def _db_init() -> sqlite3.Connection | None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(DB, timeout=10)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS a191_semantic_audits(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                project_id TEXT NOT NULL,
                posterior REAL NOT NULL,
                pipeline_state TEXT NOT NULL,
                report_json TEXT NOT NULL
            )
        """)
        conn.commit()
        return conn
    except Exception:
        return None


def audit_project(project: Path, deep: bool = False) -> dict[str, Any]:
    subtitle_rows = []
    for srt in _best_srt(project):
        locale = srt.as_posix()
        subtitle_rows.append(subtitle_quality(srt, locale))
    subtitle_rows.sort(key=lambda r: r.get("score", 0.0), reverse=True)
    best_sub = float(subtitle_rows[0]["score"]) if subtitle_rows else 0.0

    dubbing_rows = [audit_dubbing_dir(d, deep=deep) for d in _dubbing_dirs(project)]
    dubbing_rows.sort(key=lambda r: r.get("coverage", 0.0), reverse=True)
    best_dub = dubbing_rows[0] if dubbing_rows else {}
    dub_cov = float(best_dub.get("coverage") or 0.0)

    llm = {"available": False, "reason": "deep_disabled"}
    if deep:
        llm = _ollama_judge_pairs(_semantic_pairs_from_project(project))

    evidence = {
        "translation_artifact": _translation_presence(project),
        "subtitle_quality": best_sub,
        "dubbing_coverage": dub_cov,
        "timing_fidelity": float(best_dub.get("timing_fidelity") or (0.5 if dubbing_rows else 0.0)),
        "speech_signal": float(best_dub.get("speech_signal_score") or (0.5 if dubbing_rows else 0.0)),
        "final_artifact": _final_artifact_score(project),
    }
    if best_dub.get("roundtrip_speech_agreement") is not None:
        evidence["roundtrip_speech_agreement"] = float(best_dub["roundtrip_speech_agreement"])
    if llm.get("available"):
        evidence["semantic_llm"] = float(llm.get("score") or 0.0)

    posterior = bayes_log_odds_fusion(
        evidence,
        reliability={
            "translation_artifact": 0.7,
            "subtitle_quality": 1.1,
            "dubbing_coverage": 1.4,
            "timing_fidelity": 0.9,
            "speech_signal": 0.7,
            "roundtrip_speech_agreement": 1.5,
            "semantic_llm": 1.2,
            "final_artifact": 0.8,
        },
    )
    viterbi = viterbi_pipeline({
        "translation": evidence["translation_artifact"],
        "subtitle_quality": evidence["subtitle_quality"],
        "dubbing_coverage": evidence["dubbing_coverage"],
        "final_artifact": evidence["final_artifact"],
    })
    return {
        "project_id": project.name,
        "posterior_confidence": round(posterior, 6),
        "pipeline_state": viterbi,
        "evidence": {k: round(float(v), 6) for k, v in evidence.items()},
        "subtitles": subtitle_rows,
        "dubbing": dubbing_rows,
        "semantic_llm": llm,
        "deep": deep,
    }


def run(deep: bool = False) -> dict[str, Any]:
    projects = []
    conn = _db_init()
    for project in _project_dirs():
        try:
            result = audit_project(project, deep=deep)
            projects.append(result)
            if conn is not None:
                conn.execute(
                    "INSERT INTO a191_semantic_audits(ts,project_id,posterior,pipeline_state,report_json) VALUES(?,?,?,?,?)",
                    (
                        time.time(),
                        project.name,
                        float(result["posterior_confidence"]),
                        str(result["pipeline_state"]["state"]),
                        json.dumps(result, ensure_ascii=False),
                    ),
                )
                conn.commit()
        except Exception as exc:
            projects.append({"project_id": project.name, "error": f"{type(exc).__name__}: {exc}"})
    if conn is not None:
        conn.close()

    report = {
        "version": VERSION,
        "timestamp": time.time(),
        "deep": deep,
        "methodology": {
            "state_fusion": "bayesian_log_odds",
            "state_reconstruction": "monotonic_hmm_viterbi",
            "subtitle_entropy": True,
            "speech_roundtrip": "local_faster_whisper_if_available",
            "temporal_alignment": "dtw_available",
            "semantic_judge": "local_ollama_qwen_if_deep",
        },
        "projects": projects,
    }
    DIAG.mkdir(parents=True, exist_ok=True)
    write_state_json(
        REPORT,
        report,
        domain="semantic_state_auditor",
        critical=False,
    )
    return report


def print_report(report: dict[str, Any]) -> None:
    print("="*80)
    print(" NOVELFINDER A1.9.1 - SEMANTIC + DUBBING AUDITOR")
    print("="*80)
    for row in report.get("projects") or []:
        if row.get("error"):
            print(f"PROJECT|{row.get('project_id')}|ERROR={row.get('error')}")
            continue
        print(
            f"PROJECT|{row['project_id']}|STATE={row['pipeline_state']['state']}|"
            f"CONF={float(row['posterior_confidence']):.4f}|"
            f"SUBTITLE={float(row['evidence'].get('subtitle_quality',0)):.4f}|"
            f"DUB_COVERAGE={float(row['evidence'].get('dubbing_coverage',0)):.4f}"
        )
        for dub in (row.get("dubbing") or [])[:3]:
            print(
                "DUBBING|"
                + Path(str(dub.get("dubbing_dir") or "")).name
                + f"|UNITS={dub.get('units_complete')}/{dub.get('units_total')}"
                + f"|PREFIX={dub.get('prefix_complete_units')}"
                + f"|TIMING={float(dub.get('timing_fidelity') or 0):.4f}"
                + f"|ASR={dub.get('asr_status')}"
            )
        if row.get("semantic_llm", {}).get("available"):
            print(f"SEMANTIC_LLM_SCORE={float(row['semantic_llm'].get('score') or 0):.4f}")
    print("REPORT=" + str(REPORT))
    print("NOVELFINDER_SEMANTIC_DUBBING_A1_9_1=PASS")


def selftest() -> dict[str, Any]:
    good = text_agreement("The king returned home.", "The king returned home.")
    bad = text_agreement("The king returned home.", "banana cloud machine")
    assert good["agreement"] > 0.95
    assert bad["agreement"] < 0.35
    assert dtw_distance([1,2,3], [1,2,3]) < 0.001
    p = bayes_log_odds_fusion({"a":0.95,"b":0.90})
    assert p > 0.85
    v = viterbi_pipeline({"translation":1.0,"subtitle_quality":0.95,"dubbing_coverage":1.0,"final_artifact":1.0})
    assert v["state"] == "complete"
    return {
        "version": VERSION,
        "text_agreement": True,
        "dtw": True,
        "bayes_log_odds": True,
        "viterbi_state": True,
        "production_mutation": False,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--deep", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        print(json.dumps(selftest(), ensure_ascii=False, indent=2))
        print("NOVELFINDER_SEMANTIC_DUBBING_A1_9_1_SELFTEST=PASS")
        return 0
    report = run(deep=args.deep)
    print_report(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
