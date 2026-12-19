"""'Mapa operacional' (app.py): turns a FullCycleStore run summary plus the
NF-WORKER01 distributed-worker probe into the table and readiness flags the
UI shows for a running full cycle (research -> scenes -> translation ->
dubbing -> multilingual media -> validation -> learning -> publication).
"""
from __future__ import annotations

from typing import Any

# Shared with ui/dubbing_progress.py's compact strip, so both views name
# stages/statuses the same way.
STAGE_LABELS_PT = {
    "research_analysis": "Pesquisa e identificação",
    "visual_scene_analysis": "Análise visual de cenas",
    "translation": "Tradução e legendas",
    "translation_quality": "Validação automática da tradução",
    "dubbing": "Dublagem",
    "multilingual_media": "Montagem multilíngue",
    "final_validation": "Validação final",
    "learning": "Aprendizado",
    "publication": "Publicação",
}
STATUS_LABELS_PT = {
    "pending": "pendente", "running": "em execução", "paused": "pausada",
    "complete": "concluída", "failed": "falhou", "blocked": "bloqueada",
    "cancelled": "cancelada",
}


def build_production_plan(cycle_store: Any, run_id: str, worker_plan_status: dict[str, Any]) -> dict[str, Any]:
    """`worker_ready`/`fit_ready` reflect NF-WORKER01's real, always-honest
    status (see distributed_worker_adapter_a351): while the original worker
    adapter is missing from this copy, both stay False and every stage is
    scheduled on the main machine — never a fabricated remote handoff."""
    summary = cycle_store.summary(run_id)
    worker_status = dict(worker_plan_status or {})
    worker_ready = bool(worker_status.get("eligible"))
    # A ready worker still is not "fit_ready" unless it reports its remote
    # voice/sync contract actually matches this run's active dubbing setup.
    fit_ready = worker_ready and bool(worker_status.get("contract_match"))

    rows: list[dict[str, Any]] = []
    for item in summary.get("stages") or []:
        stage = str(item.get("stage") or "")
        status = str(item.get("status") or "pending")
        machine = "NF-WORKER01" if (stage == "dubbing" and fit_ready) else "Principal"
        rows.append({
            "Etapa": STAGE_LABELS_PT.get(stage, stage),
            "Status": STATUS_LABELS_PT.get(status, status),
            "Tentativas": int(item.get("attempts") or 0),
            "Tempo (s)": round(float(item.get("elapsed_seconds") or 0.0), 1),
            "Erro": str(item.get("error") or ""),
            "Máquina": machine,
        })

    return {
        "worker_ready": worker_ready,
        "fit_ready": fit_ready,
        "worker_reasons": list(worker_status.get("reasons") or []),
        "rows": rows,
        "run_status": summary.get("status", "unknown"),
        "progress_percent": summary.get("progress_percent", 0.0),
        "next_stage": summary.get("next_stage", ""),
    }
