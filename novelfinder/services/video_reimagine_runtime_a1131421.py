from __future__ import annotations
from novelfinder.core.config import derive_project_root
import json
from pathlib import Path
from typing import Any

ROOT= derive_project_root()
STATE=ROOT/"data"/"work_control"/"a11314_reimagine"/"runtime_state.json"
PROFILE=ROOT/"data"/"work_control"/"a11314_reimagine"/"generation_profile.json"

def load_json(path: Path) -> dict[str, Any]:
    try: return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception: return {}

def status() -> dict[str, Any]:
    return {"runtime_state":load_json(STATE),"generation_profile":load_json(PROFILE)}

def route(kind: str) -> str:
    p=load_json(PROFILE)
    k=kind.strip().lower()
    if k in {"image","image_generation"}: return p.get("image_route","RESOURCE_BROKER")
    if k in {"video","video_generation"}: return p.get("video_route","RESOURCE_BROKER")
    if k in {"analysis","scene_analysis"}: return p.get("analysis_route","LOCAL")
    return "RESOURCE_BROKER"
