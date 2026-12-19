from __future__ import annotations
from pathlib import Path
import json, os, tempfile
from .models import WorldState, Observation, Belief, ArtifactRecord, WorkState, ConfidenceState


class WorldStateStore:
    def __init__(self, path: Path) -> None: self.path = Path(path)

    def save(self, state: WorldState) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd,name=tempfile.mkstemp(prefix=self.path.name+".", dir=str(self.path.parent)); os.close(fd)
        tmp=Path(name)
        tmp.write_text(json.dumps(state.to_dict(), ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
        os.replace(tmp,self.path)
