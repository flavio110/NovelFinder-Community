"""Integrity checked offline Whisper Medium hypotheses for other four cue windows."""
from __future__ import annotations
import hashlib,json,math
from pathlib import Path
NAME="whisper_medium_remaining_603_605_767_829_v1.json"
def digest(p):
 h=hashlib.sha256()
 with Path(p).open("rb") as f:
  for block in iter(lambda:f.read(1024*1024),b""):h.update(block)
 return h.hexdigest()
def load_verified_remaining(bundle:dict):
 root=Path(bundle["data_dir"]).resolve()/"learning"
 folder=Path(bundle["review_folder"]).resolve()
 if not folder.is_relative_to(root.resolve()):raise ValueError("REMAINING_OUTSIDE_LEARNING")
 path=folder/NAME
 if path.is_symlink() or not path.is_file() or not 0<path.stat().st_size<200000:
  raise ValueError("REMAINING_REPORT_MISSING_OR_INVALID")
 before=digest(path)
 r=json.loads(path.read_text(encoding="utf-8"))
 if (r.get("protocol")!="caption_medium_remaining_offline_v1" or
     r.get("project_id")!=bundle["video_id"] or
     r.get("source_sha256")!=bundle["source_sha256"] or
     r.get("proposal_sha256")!=bundle["proposal_sha256"] or
     r.get("technical_evidence_only") is not True or
     r.get("dubbing_authorized") is not False or
     r.get("publication_authorized") is not False):
  raise ValueError("REMAINING_REPORT_IDENTITY_INVALID")
 ids={603,605,767,829};expected={x["id"]:x for x in bundle["segments"]}
 rows=r.get("clips")
 if not isinstance(rows,list) or len(rows)!=len(ids):raise ValueError("REMAINING_MISSING_CLIPS")
 by_id={}
 for row in rows:
  sid=row.get("segment_id")
  if type(sid) is not int or sid in by_id or sid not in ids or sid not in expected:
   raise ValueError("REMAINING_INVALID_CLIP_ID")
  original=expected[sid]
  if (row.get("audio_sha256")!=original["audio_excerpt_sha256"] or
      row.get("cue")!=[original["start"],original["end"]] or
      row.get("window")!=original["audio_excerpt_span"]):
   raise ValueError("REMAINING_AUDIO_SOURCE_MISMATCH")
  audio=Path(original["audio_file"])
  if audio.is_symlink() or not audio.is_file() or digest(audio)!=row["audio_sha256"]:
   raise ValueError("REMAINING_AUDIO_CHANGED")
  hypos=row.get("hypotheses")
  if not isinstance(hypos,list) or len(hypos)>35:raise ValueError("REMAINING_BAD_HYPOTHESES")
  for h in hypos:
   if not isinstance(h,dict) or not isinstance(h.get("text"),str) or len(h["text"])>300:
    raise ValueError("REMAINING_INVALID_SPEECH")
   a,b=h.get("start"),h.get("end")
   if (any(type(v) not in (int,float) or not math.isfinite(v) for v in (a,b))
       or a>b or a<original["audio_excerpt_span"][0]-.05
       or b>original["audio_excerpt_span"][1]+.05):
    raise ValueError("REMAINING_BAD_SPEECH_INTERVAL")
  by_id[sid]=row
 if set(by_id)!=ids or digest(path)!=before:raise ValueError("REMAINING_INCOMPLETE_OR_CHANGED")
 return {"sha256":before,"clips":by_id}
