"""
novelfinder.verification — candidate work verification.

Public API::

    from novelfinder.verification import (
        VerificationStatus,
        EvidenceRecord,
        VerificationConclusion,
        make_evidence,
        verify_candidate,
    )
"""
from novelfinder.verification.candidate import (
    EvidenceRecord,
    VerificationConclusion,
    VerificationStatus,
    make_evidence,
)
from novelfinder.verification.verifier import verify_candidate

__all__ = [
    "VerificationStatus",
    "EvidenceRecord",
    "VerificationConclusion",
    "make_evidence",
    "verify_candidate",
]
