"""Technical, fail-closed integrity evidence for the multilingual media package.

Acceptance here means file integrity only; it is never an upload authorization.
"""
from __future__ import annotations
import hashlib
from pathlib import Path
from typing import Any

PROTOCOL = "novelfinder_multilingual_package_integrity_v1"

def _digest(path: str) -> dict[str, Any] | None:
    if not path:
        return None
    p=Path(path)
    if not p.is_file() or p.is_symlink() or p.stat().st_size<=0:
        return None
    h=hashlib.sha256()
    with p.open("rb") as stream:
        for block in iter(lambda:stream.read(1024*1024),b""):
            h.update(block)
    return {"size":p.stat().st_size,"sha256":h.hexdigest()}

def package_integrity(*, source_video: str, languages: dict[str,dict[str,Any]],
                      master_path: str="", master_status: str="") -> dict[str,Any]:
    source=_digest(source_video)
    entries={}
    problems=[]
    if source is None:problems.append("source_video_missing_or_empty")
    for language,data in sorted(languages.items()):
        records={}
        uses_original=bool(data.get("uses_original_audio"))
        required=("subtitle_srt",) if uses_original else ("subtitle_srt","video")
        for key in ("subtitle_srt","subtitle_vtt","subtitle_ass","translation_json","video","audio_track"):
            value=str(data.get(key) or "")
            verified=_digest(value)
            if value:
                records[key]={"path":value,"integrity":verified}
                if verified is None:problems.append(language+":"+key+":unavailable")
            elif key in required:
                problems.append(language+":"+key+":missing")
        entries[language]={"uses_original_audio":uses_original,"files":records}
    master=_digest(master_path)
    if master_status=="ready" and master is None:
        problems.append("master_missing_or_empty")
    return {
      "protocol":PROTOCOL,
      "decision":"ACEITO" if not problems else "REJEITADO",
      "reason_codes":problems,
      "source_video":{"path":source_video,"integrity":source},
      "languages":entries,
      "master":{"path":master_path,"integrity":master},
      "external_publication_allowed":False,
      "automatic_human_approval":False,
    }

def verify_package_integrity(record: dict[str,Any]) -> bool:
    if record.get("protocol")!=PROTOCOL or record.get("decision")!="ACEITO" or record.get("reason_codes"):
        return False
    if record.get("external_publication_allowed") is not False:
        return False
    source=record.get("source_video") or {}
    if _digest(str(source.get("path") or ""))!=source.get("integrity"):return False
    for info in (record.get("languages") or {}).values():
        for entry in (info.get("files") or {}).values():
            if _digest(str(entry.get("path") or ""))!=entry.get("integrity"):
                return False
    master=record.get("master") or {}
    if master.get("path") and _digest(str(master["path"]))!=master.get("integrity"):
        return False
    return True
