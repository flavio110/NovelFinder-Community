from __future__ import annotations
from .base import CapabilityAdapter, CapabilityResult
class AcousticFallbackAdapter(CapabilityAdapter):
    name="acoustic-local"
    def available(self)->bool: return True
    def run(self, **kwargs)->CapabilityResult:
        # Intentionally conservative: produces UNKNOWN rather than fabricating identity.
        return CapabilityResult(True,[{"kind":"speaker_unknown","source":self.name,"payload":{"hypotheses":{"unknown":1.0}}}],{"degraded":True})
