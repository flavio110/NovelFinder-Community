"""Bounded explanations of rejected drafts, never acceptance or approval."""
from __future__ import annotations

def record_rejection(diagnostics, segment, candidate, *, stage, target_language):
    from novelfinder.services import subtitle_quality
    from novelfinder.services.translation import _translation_meta_leak, _translation_text_corrupted
    text=str(candidate or "").strip()
    reason=[]
    if not text:
        reason.append("empty_or_missing_model_output")
    else:
        if _translation_meta_leak(text):
            reason.append("prompt_leak")
        if _translation_text_corrupted(text):
            reason.append("corrupted_output")
        if subtitle_quality.HAN_RE.search(text):
            reason.append("han_text_remaining")
        issues=subtitle_quality.translation_quality_issues(
            segment.text,text,target_language=target_language,
            duration=max(0.25,float(getattr(segment,"end",2))-float(getattr(segment,"start",0))))
        reason.extend(issues[:12])
        if not reason:
            reason.append("other_quality_gate")
    entry={"id":int(segment.id),"stage":str(stage),"reason_codes":reason[:12],
           "candidate_excerpt":text[:240],"candidate_truncated":len(text)>240}
    details=diagnostics.setdefault("ollama_rejection_details",[])
    if len(details)<60:
        details.append(entry)
