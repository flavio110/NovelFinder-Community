"""Read-only, fail-closed optional Whisper Medium comparison evidence."""
from hashlib import sha256
from pathlib import Path
import json, math

FILENAME="whisper_medium_544_707_offline_v1.json"

def filehash(path):
    h=sha256()
    with Path(path).open("rb") as f:
        while chunk:=f.read(1024*1024):
            h.update(chunk)
    return h.hexdigest()

def _number(value):
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value):
        raise ValueError("MEDIUM_INVALID_TIME")
    return float(value)

def load_verified_medium(bundle, *, pinned_sha=None):
    folder=Path(bundle["review_folder"]).resolve()
    root=(Path(bundle["data_dir"]).resolve()/"learning").resolve()
    if not folder.is_relative_to(root):raise ValueError("MEDIUM_INVALID_FOLDER")
    path=folder/FILENAME
    if not path.exists() and not path.is_symlink():return None
    if path.is_symlink() or not path.is_file() or not 0<path.stat().st_size<300000:
        raise ValueError("MEDIUM_INVALID_FILE")
    raw=path.read_bytes()
    identity=sha256(raw).hexdigest()
    if pinned_sha is not None and identity!=pinned_sha:
        raise ValueError("MEDIUM_CHANGED_SINCE_OPENING")
    report=json.loads(raw.decode("utf-8-sig"))
    if (report.get("protocol")!="whisper_medium_544_707_offline_evidence_v1"
        or report.get("project_id")!=bundle["video_id"]
        or report.get("source_sha256")!=bundle["source_sha256"]
        or report.get("proposal_sha256")!=bundle["proposal_sha256"]
        or report.get("device")!="cpu"
        or report.get("status")!="technical_hypotheses_pending_human_listening"
        or any(report.get(k) is not False for k in ("human_approved","dubbing_authorized","publication_authorized"))):
        raise ValueError("MEDIUM_INVALID_IDENTITY")
    rows=report.get("clips")
    if not isinstance(rows,list) or len(rows)!=2:raise ValueError("MEDIUM_INVALID_ROWS")
    expected={x["id"]:x for x in bundle["segments"] if x["id"] in (544,707)}
    if set(expected)!={544,707}:raise ValueError("MEDIUM_INVALID_BUNDLE")
    by_id={}
    for row in rows:
        sid=row.get("segment_id")
        if type(sid) is not int or sid not in expected or sid in by_id:
            raise ValueError("MEDIUM_INVALID_SEGMENT")
        src=expected[sid]
        if (row.get("audio_sha256")!=src["audio_excerpt_sha256"]
            or row.get("cue_span")!=[src["start"],src["end"]]
            or row.get("audio_excerpt_span")!=src["audio_excerpt_span"]):
            raise ValueError("MEDIUM_STALE_TIMING")
        wav=Path(src["audio_file"])
        if not wav.is_file() or wav.is_symlink() or filehash(wav)!=src["audio_excerpt_sha256"]:
            raise ValueError("MEDIUM_AUDIO_CHANGED")
        segments=row.get("segments")
        if not isinstance(segments,list) or len(segments)>20:
            raise ValueError("MEDIUM_INVALID_HYPOTHESES")
        previous=src["audio_excerpt_span"][0]
        start_window,end_window=src["audio_excerpt_span"]
        for item in segments:
            if not isinstance(item,dict) or not isinstance(item.get("text"),str) or len(item["text"])>300:
                raise ValueError("MEDIUM_INVALID_TEXT")
            a,b=_number(item.get("start")),_number(item.get("end"))
            if a<start_window-.01 or b>end_window+.01 or b<a or a<previous-.05:
                raise ValueError("MEDIUM_INVALID_SPAN")
            previous=b
            words=item.get("words")
            if not isinstance(words,list) or len(words)>200:raise ValueError("MEDIUM_INVALID_WORDS")
            for word in words:
                if not isinstance(word,dict) or not isinstance(word.get("text"),str) or len(word["text"])>40:
                    raise ValueError("MEDIUM_INVALID_WORD")
                wa,wb=_number(word.get("start")),_number(word.get("end"))
                prob=_number(word.get("probability"))
                if wa<a-.05 or wb>b+.05 or wb<wa or not 0<=prob<=1:
                    raise ValueError("MEDIUM_INVALID_WORD_SPAN")
        by_id[sid]=row
    if filehash(path)!=identity:raise ValueError("MEDIUM_CHANGED_DURING_READ")
    return {"sha256":identity,"clips":by_id}
