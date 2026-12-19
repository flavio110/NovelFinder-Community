from __future__ import annotations
from .base import CapabilityAdapter, CapabilityResult
class SortFormerAdapter(CapabilityAdapter):
    name="nvidia-sortformer"
    def available(self)->bool:
        # Package presence is not enough: run() intentionally has no model binding yet.
        return False
    def run(self, **kwargs)->CapabilityResult:
        # Binding deliberately isolated. When NeMo API/version is confirmed, only this adapter changes.
        return CapabilityResult(False,[],{"binding_ready":False},"sortformer_binding_not_configured")
