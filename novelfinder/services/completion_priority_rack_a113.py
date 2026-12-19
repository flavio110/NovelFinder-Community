from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object, is_unresolved

"""Deterministic priority and safety rack for NovelFinder's AI Work Center.

Candidate-only module.  It does not read or mutate NovelFinder state by itself.
The caller supplies work-item dictionaries and receives ranked decisions.
"""

from dataclasses import asdict, dataclass
import json
import math
import re
from pathlib import Path
from typing import Any, Iterable


VERSION = "A1.13.12.10.13A.4.1.4-codex-solo-priority-rack-python-evidence-1"


def runtime_codex_allowed_prefixes(policy_id: str, site_token: str, root: Path | str | None = None):
    value = policy_site_value(policy_id, site_token)
    if not is_unresolved(value):
        return value
    base = Path(root).resolve() if root is not None else Path(__file__).resolve().parents[2]
    path = base / "data" / "work_control" / "codex_solo_runtime_overrides.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return value
    candidate = raw.get(policy_id) if isinstance(raw, dict) else None
    # Deliberately narrow: runtime authorization can only grant the production
    # package scope. app.py remains separately allowed by the callers.
    if candidate == "novelfinder/":
        return candidate
    return value

TERMINAL_STATES = {"done", "complete", "completed", "obsolete", "superseded", "cancelled", "canceled"}
PROCESS_SUMMARIES = {
    "python.exe", "pythonw.exe", "cmd.exe", "powershell.exe", "streamlit.exe",
    "ollama.exe", "ollama app.exe", "llama-server.exe",
}
HISTORICAL_WAKE = re.compile(
    r"\bautoresume\s+wake\b.*\b(?:pre[- _]?debounce|pre[- _]?stage|consumed|archiv(?:e|ed|ado))\b",
    re.I,
)
HISTORICAL_PATH = re.compile(r"(?:^|[\\/])(?:backups?|archives?|historical)(?:[\\/]|$)", re.I)
EVIDENCE_ONLY = re.compile(
    r"(?:\bverification\s+report\b|\bevidence\s+resolver\s+report\b|^install\s+\d|^[0-9a-f]{64}\s+—)",
    re.I,
)
CODE_CANDIDATE = re.compile(r"\b(candidate|proposal|patch|hotfix|code[ _-]?fix|unit[ _-]?test|binding)\b", re.I)
ENGINEERING_ACTION = re.compile(
    r"\b(?:simplify|refactor|micro[- _]?refactor|large_module|branch_complexity|many_functions|large_source_bytes)\b",
    re.I,
)
PYTHON_PATH_IN_TEXT = re.compile(
    r"(?i)(?:[A-Za-z]:[\\/])?(?:[A-Za-z0-9_.-]+[\\/])+[A-Za-z0-9_.-]+\.py\b"
)

TERMINAL_PROJECT_IDS = {"7mpPK4ER64s", "sKAqaG_rRmI"}

# S3 safety cap (2026-09-16): max autonomous apply attempts for a code_fix item
# before it leaves the actionable rack and waits for a human. Prevents the
# active resource livelock of a never-passing code fix being retried forever.
MAX_AUTONOMOUS_CODE_ATTEMPTS = 3

STATE_URGENCY = {
    "failed": 1.00,
    "stalled": 0.96,
    "blocked": 0.90,
    "ready": 0.86,
    "retry": 0.82,
    "verify_only": 0.76,
    "review": 0.60,
    "discovered": 0.50,
    "running": 0.30,
    "wait_external": 0.20,
    "done": 0.00,
    "complete": 0.00,
}

DOMAIN_CRITICALITY = {
    "infrastructure": 1.00,
    "code": 0.96,
    "cognitive": 0.94,
    "research": 0.84,
    "training": 0.76,
    "dubbing": 0.72,
    "media": 0.70,
    "translation": 0.68,
    "publishing": 0.58,
    "adult_media": 0.52,
    "project": 0.60,
}

def _float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _metadata(item: dict[str, Any]) -> dict[str, Any]:
    value = item.get("metadata")
    return value if isinstance(value, dict) else {}


def human_gate_reasons(item: dict[str, Any]) -> list[str]:
    """Return mandatory human gates derived from policy and work semantics.

    All keyword/domain categories (financial_cost / destructive_change /
    external_publication / adult_content / credentials_or_access /
    stable_promotion) were removed by explicit, informed project-owner
    authorization (2026-09-15), and external_dependency was removed the same
    way (2026-09-16): codex_solo_autorun now applies every category of change
    fully autonomously. The ONLY remaining automatic-execution brake is the
    separate risk_score>0.35 gate in classify_lane() -- items above that
    threshold still route to the human_gate lane, where the operator can
    release them via the '🔒 ...' panel's Aprovar button (which stamps
    metadata.human_gate_approved=True, honored below). This function therefore
    returns no reasons on its own anymore."""
    metadata = _metadata(item)
    if bool(metadata.get("human_gate_approved")):
        return []
    return []


def infer_action_kind(item: dict[str, Any]) -> str:
    """Infer a conservative action when discovery has not produced one.

    Code candidates in review/ready/retry states must enter preparation instead
    of being mislabeled as generic inspections.  Explicit non-inspect planner
    decisions remain authoritative.
    """
    metadata = _metadata(item)
    explicit = str(metadata.get("ai_action_kind") or "").strip().casefold()
    if explicit and explicit != "inspect":
        return explicit
    domain = str(item.get("domain") or "").casefold()
    state = str(item.get("state") or "").casefold()
    surface = " ".join((
        str(item.get("summary") or ""),
        str(item.get("stage") or ""),
        str(metadata.get("raw_state") or ""),
    ))
    engineering_signal = bool(
        CODE_CANDIDATE.search(surface)
        or ENGINEERING_ACTION.search(surface)
    )
    open_state = state in {
        "failed", "stalled", "blocked", "ready",
        "retry", "review", "discovered",
    }
    if open_state and engineering_signal and has_authoritative_python_hint(item):
        return "code_fix"
    if (
        domain in {"code", "infrastructure"}
        and open_state
        and CODE_CANDIDATE.search(surface)
    ):
        return "code_fix"
    return explicit or "inspect"


def is_programming_item(item: dict[str, Any]) -> bool:
    domain = str(item.get("domain") or "").casefold()
    return domain == "code" or infer_action_kind(item) == "code_fix"


def _normalized_rel_candidate(value: Any) -> str:
    raw = str(value or "").strip().replace("\\", "/")
    if not raw:
        return ""
    low = raw.casefold()
    root_markers = ("c:/novelfinder/", "c:\\novelfinder\\")
    for marker in root_markers:
        if low.startswith(marker):
            raw = raw[len(marker):]
            break
    while raw.startswith("./"):
        raw = raw[2:]
    return raw.lstrip("/")


def has_authoritative_python_hint(item: dict[str, Any]) -> bool:
    """True only when discovery already points at an allowed Python source.

    JSON manifests, diagnostics and tests may remain useful evidence, but they do
    not by themselves justify entering the code-preparation lane.
    """
    metadata = _metadata(item)
    candidates = [item.get("source")]
    candidates.extend(metadata.get("ai_target_files") or [])
    summary_text = str(item.get("summary") or "")
    candidates.extend(
        match.group(0)
        for match in PYTHON_PATH_IN_TEXT.finditer(summary_text)
    )
    allowed_prefixes = runtime_codex_allowed_prefixes('legacy.novelfinder.services.completion_priority_rack_a113.allowed_prefixes.L170', 'site_8780201acf7d6aa94bb0aec5')
    blocked_prefixes = (
        "data/", "backups/", "venv/", ".venv/", "sidecars/", "tests/",
        "releases/", "dist/", "build/", "__pycache__/",
    )
    for value in candidates:
        rel = _normalized_rel_candidate(value)
        rel_cf = rel.casefold()
        if not rel_cf.endswith(".py"):
            continue
        if rel_cf.startswith(blocked_prefixes):
            continue
        if rel_cf == "app.py" or rel_cf.startswith(allowed_prefixes):
            return True
    return False


def actionability_reasons(item: dict[str, Any]) -> list[str]:
    """Explain why a discovery row must not enter the active completion rack.

    Discovery intentionally sees broad diagnostic evidence.  The Codex Solo rack
    must be narrower: terminal history, consumed wake receipts and process
    observations are evidence, not executable work.
    """
    reasons: set[str] = set()
    metadata = _metadata(item)
    state = str(item.get("state") or "").casefold()
    summary = str(item.get("summary") or "").strip()
    source = str(item.get("source") or "")
    stage = str(item.get("stage") or "").casefold()
    raw_state = str(metadata.get("raw_state") or "").casefold()

    if state in TERMINAL_STATES or item.get("terminal_at"):
        reasons.add("terminal_history")
    if HISTORICAL_WAKE.search(summary):
        reasons.add("historical_wake_receipt")
    if HISTORICAL_PATH.search(source):
        reasons.add("historical_path")
    if EVIDENCE_ONLY.search(summary):
        reasons.add("evidence_receipt_only")

    # A1.13.13A.10.9.15.18: derived transaction/control artifacts are evidence,
    # not executable work. Keep them available to discovery, but out of the
    # active Codex Solo rack unless they point at an authoritative Python target.
    source_cf = source.casefold().replace("\\", "/")
    # Completed queue envelopes inherit code summaries from their original
    # tasks. They remain evidence even when that summary contains a Python path.
    if re.fullmatch(
        r"data/work_control/codex_solo_queue/completed/[^/]+__[0-9a-f]{16}__[^/]+\.json",
        _normalized_rel_candidate(source).casefold(),
    ):
        reasons.add("queue_ack_evidence_only")
    summary_cf = summary.casefold()
    python_target = has_authoritative_python_hint(item)
    transaction_artifact = (
        "/data/transactions/code mutation v2/" in ("/" + source_cf)
        and ("/stage/manifest/" in source_cf or source_cf.endswith("/journal.json"))
    )
    manifest_receipt = "code manifest" in summary_cf and not python_target
    journal_receipt = (
        (summary_cf == "journal" or summary_cf.startswith("journal "))
        and not python_target
    )
    derived_status_receipt = (
        (
            any(token in summary_cf for token in (
                "status snapshot", "resource autopilot state",
                "autoresume waker state", "authority candidate reconciled latest",
            ))
            or _normalized_rel_candidate(source).casefold() in {
                "data/diagnostics/multilingual_memory_autowake_a11312107/state.json",
                "data/learning/continuous_learning_status.json",
            }
            or re.fullmatch(
                r"data/diagnostics/a11313a_codex_solo/cycles/cycle_\d{8}t\d{6}_\d{4}_[0-9a-f]{12}\.json",
                _normalized_rel_candidate(source).casefold(),
            ) is not None
        )
        and not python_target
    )
    if transaction_artifact:
        reasons.add("transaction_evidence_only")
    if manifest_receipt:
        reasons.add("manifest_evidence_only")
    if journal_receipt:
        reasons.add("journal_evidence_only")
    if derived_status_receipt:
        reasons.add("derived_status_evidence_only")

    project_id = str(item.get("project_id") or "")
    if project_id in TERMINAL_PROJECT_IDS or any(token in summary for token in TERMINAL_PROJECT_IDS):
        reasons.add("terminal_project_preserved")
    if summary.casefold() in PROCESS_SUMMARIES or (
        raw_state in {"listen", "listening", "running"}
        and ("connections" in stage or "process" in stage)
    ):
        reasons.add("process_observation_only")
    if "a11313a_codex_solo" in source.casefold() and source.casefold().endswith("latest.json"):
        reasons.add("self_generated_status")
    # S3 (2026-09-16): attempt cap for autonomous CODE work. Without it, a code_fix
    # item whose apply keeps failing (hard bug, or a target that can never be
    # resolved) is re-selected and re-prepared every cycle forever -- an ACTIVE
    # livelock that burns CPU/GPU/memory (exactly what competes with production).
    # After MAX_AUTONOMOUS_CODE_ATTEMPTS failures it leaves the actionable rack
    # (a human decides next). Scoped to code work so high-attempt production
    # items (e.g. dubbing retries) are unaffected.
    if (str(item.get("domain") or "").casefold() == "code"
            or str(metadata.get("ai_action_kind") or "").casefold() == "code_fix"):
        if int(_float(item.get("attempts"))) >= MAX_AUTONOMOUS_CODE_ATTEMPTS:
            reasons.add("autonomous_attempt_cap_reached")
    return sorted(reasons)


def is_actionable_item(item: dict[str, Any]) -> bool:
    return not actionability_reasons(item)


@dataclass(frozen=True)
class RackDecision:
    work_id: str
    summary: str
    score: float
    lane: str
    reasons: tuple[str, ...]
    factors: dict[str, float]
    next_rule: str

    def to_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["reasons"] = list(self.reasons)
        value["version"] = VERSION
        return value


def _proof(item: dict[str, Any], key: str) -> bool:
    metadata = _metadata(item)
    direct = metadata.get(key)
    validation = metadata.get("validation_evidence")
    nested = validation.get(key) if isinstance(validation, dict) else None
    return bool(direct if direct is not None else nested)


def classify_lane(item: dict[str, Any]) -> tuple[str, tuple[str, ...], str]:
    """Classify execution authority without performing the action."""
    gates = human_gate_reasons(item)
    if gates:
        return "human_gate", tuple(gates), "pause_and_request_explicit_authority"

    metadata = _metadata(item)
    action = infer_action_kind(item)
    mutating = action in {"code_fix", "resume", "retry"}
    if not mutating:
        return "solo_execute", (), "execute_read_only_or_verification"

    if action != "code_fix":
        return "solo_prepare", ("runtime_mutation_not_proven_low_risk",), "prepare_handoff_without_mutating_runtime"

    if not has_authoritative_python_hint(item):
        return "solo_execute", ("no_authoritative_python_target",), "verify_or_enrich_code_target_evidence"

    required = ("candidate_validated", "backup_ready", "rollback_ready", "tests_passed")
    missing = tuple(key for key in required if not _proof(item, key))
    if missing:
        return "solo_prepare", missing, "build_candidate_and_complete_validation"
    # risk_score>0.35 is the last remaining automatic-execution brake; an
    # operator can release a specific high-risk item by approving it in the UI
    # (stamps metadata.human_gate_approved=True), which bypasses only this gate.
    if _float(metadata.get("risk_score"), 1.0) > 0.35 and not bool(metadata.get("human_gate_approved")):
        return "human_gate", ("risk_above_solo_threshold",), "pause_and_request_explicit_authority"
    return "solo_execute", (), "apply_atomic_candidate_with_rollback"


def score_item(
    item: dict[str, Any],
    fairness_context: dict[str, Any] | None = None,
) -> RackDecision:
    metadata = _metadata(item)
    state = str(item.get("state") or "discovered").casefold()
    domain = str(item.get("domain") or "project").casefold()
    attempts = max(0, int(_float(item.get("attempts"))))
    age_hours = max(0.0, _float(metadata.get("source_age_hours")))
    legacy = _float(item.get("priority"), 50.0) / 100.0

    structural = _clamp(_float(metadata.get("structural_blocking"), DOMAIN_CRITICALITY.get(domain, 0.60)))
    urgency = STATE_URGENCY.get(state, 0.50)
    evidence = _clamp(_float(metadata.get("evidence_confidence"), _float(metadata.get("ai_confidence"), 0.55)))
    expected_gain = _clamp(_float(metadata.get("ai_expected_gain"), max(0.35, legacy)))
    starvation = _clamp(math.log1p(age_hours) / math.log1p(24.0 * 14.0))
    reversibility = 1.0 if _proof(item, "rollback_ready") else 0.70 if str(metadata.get("ai_action_kind") or "inspect") in {"inspect", "verify", "close", "research"} else 0.35
    efficiency = 1.0 / (1.0 + max(0.0, _float(item.get("estimated_cost_usd"))))
    novelty = 1.0 / (1.0 + attempts)

    base = (
        0.24 * structural + 0.18 * urgency + 0.15 * evidence + 0.14 * expected_gain
        + 0.10 * starvation + 0.08 * reversibility + 0.06 * efficiency + 0.05 * novelty
    )
    retry_penalty = policy_dynamic_value('dyn_b07e36655f0f98698f985ba1', 1.0 + min(1.8, attempts * 0.22))
    external_penalty = 1.45 if item.get("external_dependency") else 1.0
    risk_penalty = 1.0 + 1.5 * _clamp(_float(metadata.get("risk_score"), 0.25))
    focus = _clamp(_float(metadata.get("priority_factors", {}).get("focus_multiplier"), 1.0), 0.1, 10.0)

    fairness_context = (
        fairness_context
        if isinstance(
            fairness_context,
            dict,
        )
        else {}
    )

    work_id = str(
        item.get(
            "work_id"
        )
        or ""
    )

    fairness_row = (
        fairness_context.get(
            work_id
        )
        if work_id
        else None
    )

    if not isinstance(
        fairness_row,
        dict,
    ):
        fairness_row = {}

    progress_debt = _clamp(
        _float(
            fairness_row.get(
                "progress_debt"
            ),
            0.0,
        )
    )

    fairness_multiplier = _clamp(
        _float(
            fairness_row.get(
                "fairness_multiplier"
            ),
            1.0,
        ),
        1.0,
        1.80,
    )

    score = min(
        999.0,
        100.0
        * base
        * focus
        * fairness_multiplier
        /
        (
            retry_penalty
            * external_penalty
            * risk_penalty
        ),
    )

    lane, reasons, next_rule = classify_lane(item)
    return RackDecision(
        work_id=str(item.get("work_id") or ""),
        summary=str(item.get("summary") or item.get("stage") or item.get("work_id") or "")[:300],
        score=round(score, 3),
        lane=lane,
        reasons=reasons,
        factors={
            "structural_blocking": round(structural, 3),
            "state_urgency": round(urgency, 3),
            "evidence_confidence": round(evidence, 3),
            "expected_gain": round(expected_gain, 3),
            "starvation": round(starvation, 3),
            "reversibility": round(reversibility, 3),
            "resource_efficiency": round(efficiency, 3),
            "novelty": round(novelty, 3),
            "retry_penalty": round(retry_penalty, 3),
            "external_penalty": round(external_penalty, 3),
            "risk_penalty": round(risk_penalty, 3),
            "focus_multiplier": round(focus, 3),
            "progress_debt": round(progress_debt, 3),
            "fairness_multiplier": round(fairness_multiplier, 3),
        },
        next_rule=next_rule,
    )


def rank_work_items(
    items: Iterable[dict[str, Any]],
    fairness_context: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    rows = [dict(item) for item in items]

    pairs = [
        (
            row,
            score_item(
                row,
                fairness_context=fairness_context,
            ),
        )
        for row in rows
        if is_actionable_item(row)
    ]

    # Human-gated work always stays last.  Safe preparation and safe read-only
    # verification otherwise compete by actual importance score; this prevents
    # a low-value inspect row from starving a high-impact code candidate.
    pairs.sort(key=lambda pair: (
        1 if pair[1].lane == "human_gate" else 0,
        0 if is_programming_item(pair[0]) else 1,
        -pair[1].score,
        0 if infer_action_kind(pair[0]) == "code_fix" else 1,
        pair[1].work_id,
    ))
    return [decision.to_dict() for _, decision in pairs]
