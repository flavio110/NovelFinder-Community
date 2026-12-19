"""Read-only comparison of source and translated timing for segment 457."""
from __future__ import annotations
import hashlib,json
from pathlib import Path
from datetime import datetime,timezone
from novelfinder.services.safe_io import atomic_write_json

def compare(root:Path):
    folder=root/"data/learning"
    queue=json.loads((folder/"translation_repair_queue_E522fT8qqkM.json").read_text(encoding="utf-8"))
    path=Path(queue["source_translation"])
    digest=hashlib.sha256(path.read_bytes()).hexdigest()
    if digest!=queue["source_sha256"]:raise RuntimeError("TRANSLATION_CHANGED")
    translated={int(x["id"]):x for x in json.loads(path.read_text(encoding="utf-8"))["segments"]}
    srcfile=root/"data/analyses/E522fT8qqkM/transcript.segments.json"
    source={int(x["id"]):x for x in json.loads(srcfile.read_text(encoding="utf-8"))["segments"]}
    focus=[]
    for sid in range(451,463):
        a=source[sid];b=translated[sid]
        if a["text"]!=b["text"]:raise ValueError("SOURCE_TEXT_MISMATCH_"+str(sid))
        focus.append({
            "segment_id":sid,"text":a["text"],
            "source_start":a["start"],"source_end":a["end"],
            "translated_start":b["start"],"translated_end":b["end"],
            "start_shift_seconds":round(b["start"]-a["start"],3),
            "end_shift_seconds":round(b["end"]-a["end"],3),
        })
    expected_458=source[458]["start"]
    actual_458=translated[458]["start"]
    report={
        "protocol":"translation_alignment_source_comparison_v1",
        "generated_at_utc":datetime.now(timezone.utc).isoformat(),
        "translation_sha256":digest,
        "source_transcript_sha256":hashlib.sha256(srcfile.read_bytes()).hexdigest(),
        "focus_segments":focus,
        "segment_458_early_shift_seconds":round(expected_458-actual_458,3),
        "source_457_458_overlap":source[457]["end"]>source[458]["start"],
        "translated_457_458_overlap":translated[457]["end"]>translated[458]["start"],
        "needs_human_audio_alignment_review":True,
        "timing_change_applied":False,
        "production_modified":False,"dubbing_authorized":False,
    }
    if hashlib.sha256(path.read_bytes()).hexdigest()!=digest:raise RuntimeError("CHANGED")
    outfile=folder/"translation_alignment_source_comparison_E522fT8qqkM.json"
    atomic_write_json(outfile,report,indent=2)
    return outfile,report

if __name__=="__main__":
    path,report=compare(Path(__file__).resolve().parents[2])
    print("REPORT",path)
    print("START_SHIFT",report["segment_458_early_shift_seconds"])
    print("ORIGINAL_OVERLAP",report["source_457_458_overlap"])
    print("TRANSLATED_OVERLAP",report["translated_457_458_overlap"])
