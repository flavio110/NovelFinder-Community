from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re


@dataclass(frozen=True)
class FailureClass:
    family: str
    kind: str
    transient: bool
    retry_same_strategy: bool
    fingerprint: str


def _fingerprint(text: str) -> str:
    normalized = re.sub(r"\b\d+(?:\.\d+)?\b", "#", str(text or "").casefold())
    normalized = re.sub(r"\s+", " ", normalized).strip()
    return hashlib.sha256(normalized.encode("utf-8", "replace")).hexdigest()


def classify_failure(error: BaseException | str) -> FailureClass:
    text = f"{type(error).__name__}:{error}" if isinstance(error, BaseException) else str(error)
    low = text.casefold()
    if "resourceguardpause" in low or "resource_guard_pause" in low or "vram" in low and "insuf" in low:
        return FailureClass("resource", "resource_pressure", True, True, _fingerprint(text))
    if "noaudioreceived" in low or "no audio received" in low:
        return FailureClass("transport", "empty_audio_payload", True, False, _fingerprint(text))
    if "timeout" in low or "timed out" in low:
        return FailureClass("transport", "timeout", True, True, _fingerprint(text))
    if "undefined symbol" in low or "abi" in low:
        return FailureClass("dependency", "binary_abi_mismatch", False, False, _fingerprint(text))
    if "cannot open shared object" in low or "missinglibrary" in low or "modulenotfounderror" in low:
        return FailureClass("dependency", "runtime_dependency_unavailable", False, False, _fingerprint(text))
    if "http error 5" in low or "http 5" in low:
        return FailureClass("remote", "server_error", True, True, _fingerprint(text))
    return FailureClass("unknown", "unclassified", False, False, _fingerprint(text))
