"""Verified, read-only crosscheck between source captions, Whisper and VAD."""
from __future__ import annotations
from hashlib import sha256
import json
from pathlib import Path
from novelfinder.services.caption_speech_activity_report import load_verified_speech_activity
NAME="six_evidence_crosscheck_v1.json"
ASR="offline_asr_suspect_e23cf7d092fad3b8.json"
def digest(path:Path)->str:
 return sha256(path.read_bytes()).hexdigest()
def load_verified_crosscheck(bundle:dict,pinned_sha:str|None=None)->dict|None:
 folder=Path(bundle["review_folder"]).resolve()
 root=(Path(bundle["data_dir"]).resolve()/"learning").resolve()
 if not folder.is_relative_to(root):raise ValueError("CROSSCHECK_PATH_OUTSIDE_LEARNING")
 path=folder/NAME
 if not path.exists() and not path.is_symlink():return None
 if path.is_symlink() or not path.is_file() or not 0<path.stat().st_size<300000:
  raise ValueError("CROSSCHECK_INVALID_FILE")
 raw=path.read_bytes();identity=sha256(raw).hexdigest()
 if pinned_sha is not None and identity!=pinned_sha:
  raise ValueError("CROSSCHECK_CHANGED_SINCE_OPENING")
 report=json.loads(raw.decode("utf-8-sig"))
 if not isinstance(report,dict) or report.get("protocol")!="caption_six_evidence_crosscheck_v1" or report.get("project_id")!=bundle["video_id"] or report.get("source_transcript_sha256")!=bundle["source_sha256"] or report.get("status")!="technical_review_only_unapproved" or any(report.get(x) is not False for x in ("human_review_complete","candidate_or_production_modified","dubbing_authorized","publication_authorized")):
  raise ValueError("CROSSCHECK_UNAPPROVED_IDENTITY_INVALID")
 hashes=report.get("input_sha256")
 if not isinstance(hashes,dict):raise ValueError("CROSSCHECK_MISSING_HASHES")
 originals={"proposals":folder/"manual_source_caption_proposals.json","vad":folder/"speech_activity_triage_v1.json","whisper":folder.parent/ASR}
 if hashes.get("proposals")!=bundle["proposal_sha256"]:raise ValueError("CROSSCHECK_PROPOSAL_MISMATCH")
 for k,file in originals.items():
  if file.is_symlink() or not file.is_file() or digest(file)!=hashes.get(k):
   raise ValueError("CROSSCHECK_INPUT_CHANGED_"+k.upper())
 # The proposal file is already bound to the original review-bundle SHA.
 # Compare each displayed Whisper phrase with that proposal rather than
 # trusting an arbitrary phrase from the comparison report itself.
 source_proposals=json.loads(originals["proposals"].read_text(encoding="utf-8-sig"))
 if not isinstance(source_proposals,dict) or source_proposals.get("offline_whisper_report_sha256")!=hashes["whisper"]:
  raise ValueError("CROSSCHECK_ASR_SOURCE_IDENTITY_INVALID")
 proposal_rows=source_proposals.get("proposals")
 if not isinstance(proposal_rows,list) or len(proposal_rows)!=len(bundle["segments"]):
  raise ValueError("CROSSCHECK_SOURCE_PROPOSALS_INVALID")
 proposal_map={}
 for item in proposal_rows:
  if not isinstance(item,dict) or type(item.get("segment_id")) is not int:
   raise ValueError("CROSSCHECK_SOURCE_PROPOSAL_ID_INVALID")
  sid=item["segment_id"]
  if sid in proposal_map:raise ValueError("CROSSCHECK_SOURCE_PROPOSAL_DUPLICATED")
  proposal_map[sid]=item
 vad=load_verified_speech_activity(bundle)
 if vad is None:raise ValueError("CROSSCHECK_VAD_MISSING")
 rows=report.get("segments")
 if not isinstance(rows,list) or len(rows)!=len(bundle["segments"]):raise ValueError("CROSSCHECK_SEGMENTS_INVALID")
 expected={int(x["id"]):x for x in bundle["segments"]}
 selected={}
 for row in rows:
  if not isinstance(row,dict):raise ValueError("CROSSCHECK_ROW_INVALID")
  try:sid=int(row["segment_id"])
  except (KeyError,ValueError,TypeError) as exc:raise ValueError("CROSSCHECK_ID_INVALID") from exc
  if sid not in expected or sid in selected:raise ValueError("CROSSCHECK_ID_MISMATCH")
  original=expected[sid];evidence=vad["by_segment"][sid]
  if row.get("caption_original")!=original["source"] or row.get("cue")!=[original["start"],original["end"]] or row.get("vad_peak")!=evidence["cue_speech_probability_max"] or row.get("vad_overlap_seconds")!=evidence["speech_overlap_seconds"] or row.get("vad_intervals_absolute")!=evidence["context_speech_intervals_absolute"] or row.get("requires_original_audio_listening") is not True or row.get("verified_chinese_correction") is not None or row.get("can_publish") is not False:
   raise ValueError("CROSSCHECK_SEGMENT_MISMATCH")
  whisper=row.get("whisper_overlap")
  if not isinstance(whisper,list) or len(whisper)>15:raise ValueError("CROSSCHECK_WHISPER_INVALID")
  for h in whisper:
   if not isinstance(h,dict) or not isinstance(h.get("text"),str) or len(h["text"])>180:raise ValueError("CROSSCHECK_WHISPER_INVALID")
  original_proposal=proposal_map.get(sid)
  if not original_proposal or row.get("visual_category")!=original_proposal.get("visual_category"):
   raise ValueError("CROSSCHECK_VISUAL_SOURCE_MISMATCH")
  expected_whisper=[]
  for h in original_proposal.get("whisper_hypotheses_overlapping_cue") or []:
   cue=original_proposal["source_span"]
   overlap=round(max(0,min(cue[1],h["end"])-max(cue[0],h["start"])),3)
   expected_whisper.append({"text":h["whisper_hypothesis"],"start":h["start"],
                            "end":h["end"],"overlap_seconds":overlap})
  if whisper!=expected_whisper:
   raise ValueError("CROSSCHECK_WHISPER_SOURCE_MISMATCH")
  action=row.get("review_action")
  if not isinstance(action,str) or not (10<=len(action)<=500):
   raise ValueError("CROSSCHECK_REVIEW_ACTION_INVALID")
  selected[sid]=row
 if digest(path)!=identity:raise ValueError("CROSSCHECK_CHANGED_DURING_READ")
 return {"sha256":identity,"segments":selected}
