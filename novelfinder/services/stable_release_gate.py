from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable


STABLE_RELEASE_GATE_VERSION = "1.0.1-rc1-stability-certification-foundation-5"


@dataclass(frozen=True, slots=True)
class GateCriterion:
    key: str
    label: str
    required_for_rc: bool = False
    required_for_stable: bool = False
    optional: bool = False


_CRITERIA = (
    GateCriterion("installation_structure", "Estrutura da instalação", True, True),
    GateCriterion("code_integrity", "Integridade do código", True, True),
    GateCriterion("atomic_write", "Escrita atômica", True, True),
    GateCriterion("sqlite_runtime", "SQLite abre, grava, fecha e libera o arquivo", True, True),
    GateCriterion("ffmpeg_runtime", "FFmpeg processa uma amostra real", True, True),
    GateCriterion("diagnostics_truth", "Diagnóstico informa o modo de telemetria e a etapa ativa", True, True),
    GateCriterion("translation_rules", "Suíte determinística PT/EN sem falsos bloqueios", True, True),
    GateCriterion("translation_selective_repair", "Reparo limitado preserva segmentos já válidos", True, True),
    GateCriterion("voice_runtime_matrix", "Motores de voz são anunciados somente após prova funcional", True, True),
    GateCriterion("voice_short_path", "Áudio neural usa caminho curto e libera o workspace", True, True),
    GateCriterion("voice_cast_diversity_policy", "Elenco evita duplicações de perfil quando há alternativas", True, True),
    GateCriterion("selective_resume_engine", "Retomada de dublagem preserva unidades válidas por assinatura", True, True),
    GateCriterion("runtime_handle_cycle", "SQLite, WAV e temporários liberam handles em ciclos repetidos", True, True),
    GateCriterion("whisper_inference", "Whisper executa inferência local curta", False, True),
    GateCriterion("translation_pt_inference", "Tradução PT executa inferência local curta", False, True),
    GateCriterion("translation_en_inference", "Tradução EN executa inferência local curta", False, True),
    GateCriterion("ecapa_inference", "ECAPA executa inferência local curta", False, True),
    GateCriterion("pyannote_inference", "Pyannote executa inferência local curta", False, False, True),
    GateCriterion("yt_dlp_local", "yt-dlp inicializa localmente", False, False, True),
    GateCriterion("cuda_runtime", "CUDA executa cálculo real", False, False, True),
    GateCriterion("youtube_oauth", "OAuth YouTube validado sem upload", False, False, True),
    GateCriterion("vimeo_auth", "Autenticação Vimeo validada sem upload", False, False, True),
)

_SUCCESS = {"functional", "ok", "passed", "ready", "complete"}
_FAILURE = {"blocked", "error", "failed"}
_PENDING = {"not_tested", "optional_missing", "degraded", "warning", "pending", "unknown", ""}


def _normalized_readiness(value: Any) -> str:
    text = str(value or "").strip().casefold()
    if text in _SUCCESS:
        return "functional"
    if text in _FAILURE:
        return "blocked"
    if text in _PENDING:
        return text or "not_tested"
    return "not_tested"


def _check_map(doctor_report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    output: dict[str, dict[str, Any]] = {}
    for item in doctor_report.get("checks") or []:
        if not isinstance(item, dict):
            continue
        key = str(item.get("name") or "").strip()
        if key:
            output[key] = item
    return output


def _evidence_readiness(evidence: dict[str, Any], key: str) -> str:
    value = evidence.get(key)
    if isinstance(value, dict):
        return _normalized_readiness(value.get("readiness") or value.get("status"))
    return _normalized_readiness(value)


def evaluate_stable_release_gate(
    doctor_report: dict[str, Any],
    *,
    evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate release readiness without ever promoting an untested build.

    The doctor covers local runtime checks. Evidence covers scenarios that need a
    complete workflow or two installer passes and therefore cannot be inferred
    from package presence.
    """

    supplied_evidence = dict(evidence or {})
    checks = _check_map(doctor_report)
    rows: list[dict[str, Any]] = []
    rc_blockers: list[str] = []
    stable_blockers: list[str] = []
    stable_pending: list[str] = []
    optional_issues: list[str] = []

    for criterion in _CRITERIA:
        source = checks.get(criterion.key)
        if source is not None:
            readiness = _normalized_readiness(
                source.get("readiness") or source.get("status")
            )
            message = str(source.get("message") or "")
            origin = "system_doctor"
        else:
            readiness = _evidence_readiness(supplied_evidence, criterion.key)
            message = ""
            origin = "evidence" if criterion.key in supplied_evidence else "missing"

        row = {
            "key": criterion.key,
            "label": criterion.label,
            "readiness": readiness,
            "required_for_rc": criterion.required_for_rc,
            "required_for_stable": criterion.required_for_stable,
            "optional": criterion.optional,
            "origin": origin,
            "message": message,
        }
        rows.append(row)

        if criterion.required_for_rc and readiness != "functional":
            rc_blockers.append(criterion.key)
        if criterion.required_for_stable:
            if readiness == "blocked":
                stable_blockers.append(criterion.key)
            elif readiness != "functional":
                stable_pending.append(criterion.key)
        elif criterion.optional and readiness not in {"functional", "not_tested", "optional_missing"}:
            optional_issues.append(criterion.key)

    installer_passes = 0
    try:
        installer_passes = max(0, int(supplied_evidence.get("installer_consecutive_passes") or 0))
    except (TypeError, ValueError):
        installer_passes = 0
    if installer_passes < 2:
        stable_pending.append("installer_consecutive_passes")

    workflow_requirements = (
        "selective_resume",
        "selective_rebuild",
        "voice_distinctness",
        "handle_release_real_run",
        "english_gold_corpus",
        "portuguese_gold_corpus",
    )
    workflow_rows: list[dict[str, str]] = []
    for key in workflow_requirements:
        readiness = _evidence_readiness(supplied_evidence, key)
        workflow_rows.append({"key": key, "readiness": readiness})
        if readiness == "blocked":
            stable_blockers.append(key)
        elif readiness != "functional":
            stable_pending.append(key)

    rc_ready = not rc_blockers
    stable_ready = rc_ready and not stable_blockers and not stable_pending
    if stable_ready:
        status = "stable_ready"
    elif rc_ready:
        status = "rc_candidate"
    else:
        status = "blocked"

    # Keep order deterministic while removing duplicates.
    stable_blockers = list(dict.fromkeys(stable_blockers))
    stable_pending = list(dict.fromkeys(stable_pending))
    optional_issues = list(dict.fromkeys(optional_issues))

    return {
        "version": STABLE_RELEASE_GATE_VERSION,
        "target": "NovelFinder 1.0.1 Stable",
        "status": status,
        "ready_for_rc": rc_ready,
        "ready_for_stable": stable_ready,
        "rc_blockers": rc_blockers,
        "stable_blockers": stable_blockers,
        "stable_pending": stable_pending,
        "optional_issues": optional_issues,
        "installer_consecutive_passes": installer_passes,
        "criteria": rows,
        "workflow_evidence": workflow_rows,
        "policy": {
            "new_features_allowed": stable_ready,
            "optional_modules_never_block_core": True,
            "stable_label_requires_all_mandatory_evidence": True,
            "translation_repair_wave_limit": 50,
            "translation_gold_corpus_requires_real_segments": True,
        },
    }


def stable_gate_summary(gate: dict[str, Any]) -> str:
    status = str(gate.get("status") or "blocked")
    if status == "stable_ready":
        return "Todos os critérios obrigatórios da 1.0.1 Stable foram comprovados."
    if status == "rc_candidate":
        pending = len(gate.get("stable_pending") or [])
        blockers = len(gate.get("stable_blockers") or [])
        return (
            "Base apta para RC, ainda não certificada como Stable: "
            f"{pending} evidência(s) pendente(s), {blockers} bloqueio(s)."
        )
    return (
        "Base ainda bloqueada para RC: "
        f"{len(gate.get('rc_blockers') or [])} critério(s) essencial(is) falharam."
    )


def criterion_keys() -> tuple[str, ...]:
    return tuple(item.key for item in _CRITERIA)
