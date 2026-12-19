from __future__ import annotations
import json, math, os, time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable

VERSION="1.3-contextual-source-fidelity"
ROOT=Path(__file__).resolve().parents[2]

@dataclass(frozen=True)
class QualityPolicy:
    min_translation_coverage: float=95.0
    max_review_ratio: float=0.05
    max_empty_ratio: float=0.01
    min_dubbing_coverage: float=95.0
    max_duration_drift_ratio: float=0.04
    max_failed_tts_ratio: float=0.02

def _root(root=None)->Path:
    return Path(root).resolve() if root else ROOT

def _policy_path(root=None)->Path:
    return _root(root)/"data/settings/quality_gate_policy.json"

def load_policy(root=None)->QualityPolicy:
    p=QualityPolicy(); path=_policy_path(root)
    if not path.is_file(): return p
    try:
        raw=json.loads(path.read_text(encoding="utf-8"))
        base=asdict(p); base.update({k:v for k,v in raw.items() if k in base})
        return QualityPolicy(**base)
    except Exception: return p

def _status(seg:Any)->str:
    return str(getattr(seg,"translation_status","") or "").casefold()

def translation_report(segments:Iterable[Any],root=None)->dict[str,Any]:
    from novelfinder.services.subtitle_quality import (
        has_blocking_quality_issue,
        source_contexts_by_id,
        translation_quality_issues,
    )
    from novelfinder.services.translation_semantic_review import machine_translation_segment_accepted
    from novelfinder.services.translation_source_recovery import is_evidence_backed_exclusion
    items=list(segments); total=len(items); p=load_policy(root)
    source_contexts = source_contexts_by_id(items)
    translated=review=warning_review=empty=accepted=rejected=excluded=0
    issues=[]
    for s in items:
        text=str(getattr(s,"translated_text","") or "").strip()
        status=_status(s)
        q=list(getattr(s,"quality_issues",None) or [])
        target_language = str(getattr(s,"target_language","") or "")
        source_language = str(getattr(s, "source_language", "") or "")
        same_language_original = (
            source_language.casefold() == target_language.casefold()
            and str(getattr(s, "text", "") or "").strip() == text
        )
        context = source_contexts.get(int(getattr(s,"id",0)), {})
        if text and target_language and not same_language_original:
            try:
                duration = max(0.25, float(getattr(s,"end")) - float(getattr(s,"start")))
            except (AttributeError, TypeError, ValueError):
                duration = None
            q.extend(translation_quality_issues(
                str(getattr(s,"text","") or ""),
                text,
                target_language=target_language,
                source_language=source_language,
                duration=duration,
                context_before=context.get("before",""),
                context_after=context.get("after",""),
            ))
            q = list(dict.fromkeys(issue for issue in q if issue))
        row = {
            "id": getattr(s, "id", None),
            "start": getattr(s, "start", None),
            "end": getattr(s, "end", None),
            "source_language": source_language,
            "text": str(getattr(s,"text","") or ""),
            "translated_text": text,
            "acceptance_status": str(getattr(s,"acceptance_status","") or ""),
            "semantic_judge_status": str(getattr(s,"semantic_judge_status","") or ""),
            "semantic_judge_candidate_sha256": str(getattr(s,"semantic_judge_candidate_sha256","") or ""),
            "semantic_judge_reason": str(getattr(s,"semantic_judge_reason","") or ""),
            "semantic_judge_model": str(getattr(s,"semantic_judge_model","") or ""),
            "semantic_judge_evidence": getattr(s,"semantic_judge_evidence",None),
            "quality_issues": q,
            "translation_status": status,
            "source_recovery": getattr(s,"source_recovery",None),
        }
        if status.startswith("translated") and text:
            translated+=1
        if not text:
            empty+=1
        row_accepted = bool(target_language and machine_translation_segment_accepted(
            row, target_language,
            context_before=context.get("before", ""),
            context_after=context.get("after", ""),
            source_language=row["source_language"],
        ))
        row_excluded = (
            str(row["acceptance_status"]).casefold()=="excluded"
            and is_evidence_backed_exclusion(s)
        )
        if row_accepted:
            accepted+=1
        elif row_excluded:
            excluded+=1
        else:
            rejected+=1
            review+=1
        if q and not has_blocking_quality_issue(q):
            warning_review+=1
    coverage=(translated/total*100.0) if total else 100.0
    review_ratio=(review/total) if total else 0.0
    warning_ratio=(warning_review/total) if total else 0.0
    empty_ratio=(empty/total) if total else 0.0
    if coverage < p.min_translation_coverage: issues.append(f"coverage {coverage:.2f}%")
    if rejected: issues.append(f"machine_rejected_segments {rejected}")
    if review_ratio > p.max_review_ratio: issues.append(f"rejected_ratio {review_ratio:.4f}")
    if empty_ratio > p.max_empty_ratio: issues.append(f"empty_ratio {empty_ratio:.4f}")
    return {"version":VERSION,"gate":"translation","passed":not issues,"total":total,
            "translated":translated,"accepted":accepted,"rejected":rejected,"excluded":excluded,
            "needs_review":review,"warning_review":warning_review,"empty":empty,
            "coverage_percent":round(coverage,3),"review_ratio":round(review_ratio,5),
            "warning_ratio":round(warning_ratio,5),"empty_ratio":round(empty_ratio,5),
            "issues":issues,"policy":asdict(p)}

def dubbing_report(*,expected_seconds:float,actual_seconds:float,failed_tts:int=0,total_tts:int=0,
                   coverage_percent:float=100.0,root=None)->dict[str,Any]:
    p=load_policy(root)
    expected=max(0.0,float(expected_seconds or 0)); actual=max(0.0,float(actual_seconds or 0))
    drift=abs(actual-expected)/expected if expected else 0.0
    fail_ratio=(max(0,int(failed_tts))/max(1,int(total_tts))) if total_tts else 0.0
    issues=[]
    if coverage_percent < p.min_dubbing_coverage: issues.append(f"coverage {coverage_percent:.2f}%")
    if drift > p.max_duration_drift_ratio: issues.append(f"duration_drift {drift:.4f}")
    if fail_ratio > p.max_failed_tts_ratio: issues.append(f"tts_failure_ratio {fail_ratio:.4f}")
    return {"version":VERSION,"gate":"dubbing","passed":not issues,
            "expected_seconds":round(expected,3),"actual_seconds":round(actual,3),
            "duration_drift_ratio":round(drift,6),"tts_failure_ratio":round(fail_ratio,6),
            "coverage_percent":round(float(coverage_percent),3),"issues":issues,"policy":asdict(p)}

def persist(report:dict[str,Any],name:str,root=None)->Path:
    r=_root(root); out=r/"diagnostics/quality_gates"/f"{name}.json"; out.parent.mkdir(parents=True,exist_ok=True)
    tmp=out.with_suffix(".tmp")
    payload=dict(report); payload["timestamp"]=time.time()
    tmp.write_text(json.dumps(payload,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    json.loads(tmp.read_text(encoding="utf-8")); os.replace(tmp,out)
    return out
