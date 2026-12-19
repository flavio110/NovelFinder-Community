from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
import time
from pathlib import Path
from .base import CapabilityAdapter, CapabilityResult

class PyannoteAdapter(CapabilityAdapter):
    name="pyannote-community-1"
    def __init__(self, root: Path|str|None=None): self.root=derive_project_root(root)
    def available(self)->bool:
        try:
            from novelfinder.services.neural_audio_bridge import neural_cast_engine_status
            s=neural_cast_engine_status(self.root)
            capability = dict(s.get("pyannote") or {})
            if not capability.get("functional"):
                return False
            from novelfinder.services.neural_audio_bridge import speaker_diarization
            return callable(speaker_diarization)
        except Exception: return False
    def run(self, *, audio_path, max_speakers=None, timeout=2.0, **kwargs)->CapabilityResult:
        started=time.perf_counter()
        try:
            from novelfinder.services.neural_audio_bridge import speaker_diarization
            result=speaker_diarization(Path(audio_path), max_speakers=max_speakers, root=self.root, timeout=timeout)
            turns=result.get("turns") or []
            return CapabilityResult(bool(result.get("ok")), [{"kind":"diarization_turn","source":self.name,"payload":x} for x in turns],
                                    {"seconds":time.perf_counter()-started,"turns":len(turns)}, str(result.get("error") or ""))
        except Exception as exc:
            return CapabilityResult(False,[],{"seconds":time.perf_counter()-started},f"{type(exc).__name__}: {exc}")
