from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
import hashlib, json
from typing import Any

VERSION = "1.2-optimization-3-multilingual"

def normalize_language(code: str) -> str:
    c = str(code or "").strip().replace("_", "-")
    parts = c.split("-")
    if len(parts) == 1:
        return parts[0].lower()
    return parts[0].lower() + "-" + parts[1].upper()

def translation_key(text: str, source: str, target: str, engine: str = "") -> str:
    raw = {
        "text": str(text),
        "source": normalize_language(source),
        "target": normalize_language(target),
        "engine": str(engine),
    }
    return hashlib.sha256(json.dumps(raw, ensure_ascii=False, sort_keys=True).encode()).hexdigest()

def validate_translation(source_text: str, translated_text: str, *, min_ratio: float=.20, max_ratio: float=5.0) -> dict[str, Any]:
    s = str(source_text or "").strip()
    t = str(translated_text or "").strip()
    reasons = []
    if not t:
        reasons.append("empty_translation")
    if s and t:
        ratio = len(t) / max(1, len(s))
        if ratio < min_ratio:
            reasons.append("translation_too_short")
        if ratio > max_ratio:
            reasons.append("translation_too_long")
        if len(s) >= 24 and s.casefold() == t.casefold():
            reasons.append("unchanged_text")
    else:
        ratio = 0.0
    return {"valid": not reasons, "length_ratio": round(ratio, 4), "reasons": reasons}

def language_job_plan(*, languages: list[str], cpu_percent: float, gpu_percent: float,
                      ram_percent: float, vram_percent: float, gpu_available: bool=False,
                      gpu_temp_c: float=90.0, max_parallel: int=1) -> dict[str, Any]:
    langs = []
    for x in languages:
        n = normalize_language(x)
        if n and n not in langs:
            langs.append(n)
    cpu=policy_dynamic_value('dyn_683d40d338f5e27c164b3274', float(cpu_percent)); gpu=policy_dynamic_value('dyn_aefff9e63d2031a77ecef551', float(gpu_percent)); ram=policy_dynamic_value('dyn_818800a4d98fdc9553cae9ce', float(ram_percent))
    vram=policy_dynamic_value('dyn_e1f0f3e6d8bd48e2e4e0018f', float(vram_percent)); temp=float(gpu_temp_c)
    if cpu >= 90.0 or ram >= 90.0 or temp >= 80 or vram >= 95.0:
        parallel = 1
        action = "brake"
    elif gpu_available and cpu >= 65.0 and gpu < 70.0 and temp < 76 and vram < 82.0:
        parallel = policy_dynamic_value('dyn_5fb70b948b3219371bf7c13e', min(max_parallel, 2))
        action = "prefer_gpu_translation_backend"
    elif cpu >= 75.0 or ram >= 82.0:
        parallel = 1
        action = "reduce_parallel_languages"
    else:
        parallel = policy_dynamic_value('dyn_9eb20c12f42100b95c075621', min(max_parallel, 2 if len(langs) > 1 else 1))
        action = "normal"
    return {"languages": langs, "parallel": parallel, "action": action}

def checkpoint_plan(items: list[dict[str, Any]]) -> dict[str, Any]:
    done=[]; retry=[]; pending=[]
    for item in items:
        lang=normalize_language(item.get("language",""))
        status=str(item.get("status","pending")).casefold()
        if status in {"done","complete","completed","ok"}:
            done.append(lang)
        elif status in {"failed","paused","resource_guard_pause","retry"}:
            retry.append(lang)
        else:
            pending.append(lang)
    return {"done":done,"retry":retry,"pending":pending,
            "resume_order":retry+pending}

def segment_batch_size(*, average_chars: int, cpu_percent: float, ram_percent: float,
                       current: int=16, minimum: int=4, maximum: int=32) -> dict[str, Any]:
    cur=max(minimum,min(maximum,int(current)))
    cpu=policy_dynamic_value('dyn_e51ff601443cd1e1cd917aa3', float(cpu_percent)); ram=policy_dynamic_value('dyn_9355363b1c7480010ebcc8ef', float(ram_percent)); chars=max(1,int(average_chars))
    if cpu >= 75.0 or ram >= 82.0:
        size=max(minimum,cur//2); action="reduce"
    elif chars >= 800:
        size=max(minimum,cur-4); action="reduce_long_segments"
    elif cpu <= 45.0 and ram <= 65.0 and chars <= 400:
        size=min(maximum,cur+4); action="increase"
    else:
        size=cur; action="hold"
    return {"batch_size":size,"action":action}

def quality_gate(source_text: str, translated_text: str, *, detected_language: str="",
                 expected_language: str="") -> dict[str, Any]:
    base=validate_translation(source_text,translated_text)
    reasons=list(base["reasons"])
    detected=normalize_language(detected_language)
    expected=normalize_language(expected_language)
    if detected and expected and detected.split("-")[0] != expected.split("-")[0]:
        reasons.append("language_mismatch")
    return {"approved":not reasons,"reasons":reasons,
            "length_ratio":base["length_ratio"],"detected":detected,"expected":expected}
