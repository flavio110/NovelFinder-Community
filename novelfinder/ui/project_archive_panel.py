"""Read-only Streamlit panel for the controlled project archive rollout."""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
import time
from typing import Any

from novelfinder.services.project_archiver_v1 import (
    archive_analysis_project,
    read_analysis_completion_state,
)


_STATUS_LABELS = {
    "complete": "Concluído",
    "completed": "Concluído",
    "done": "Concluído",
    "success": "Concluído",
    "passed": "Concluído",
    "published": "Publicado",
    "running": "Em andamento",
    "ready_for_publication": "Aguardando publicação",
    "pending": "Pendente",
    "blocked": "Bloqueado",
    "failed": "Falhou",
    "unknown": "Desconhecido",
}

_BLOCKER_LABELS = {
    "canonical_database_missing": "Banco de estado canônico ausente",
    "canonical_schema_missing": "Estrutura do banco não reconhecida",
    "canonical_run_missing": "Execução canônica ausente",
    "canonical_project_identity_mismatch": "Identidade do projeto não confere",
    "canonical_completion_not_confirmed": "Conclusão do projeto não confirmada",
    "canonical_read_failed": "Não foi possível ler o estado do projeto",
    "destination_protection_unconfirmed": "Proteção do destino ainda não foi verificada",
    "project_not_complete": "Projeto ainda não está concluído",
    "activity_time_unknown": "Data da última atividade desconhecida",
    "retention_window_not_elapsed": "Período mínimo de retenção ainda não passou",
    "sensitive_path_present": "Há arquivos sensíveis no projeto",
    "source_scan_failed": "Falha ao consultar metadados dos arquivos",
    "symlink_present": "Há caminho simbólico no projeto",
    "no_archivable_files": "Nenhum arquivo arquivável encontrado",
}


def configured_worker_archive_root(project_root: str | Path) -> Path | None:
    """Read only the worker share setting; never probe or write to the share."""
    config_path = Path(project_root) / "data" / "config" / "distributed_worker.json"
    try:
        payload = json.loads(config_path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict) or not payload.get("enabled", True):
        return None
    archive_value = str(payload.get("archive_root") or "").strip()
    if archive_value:
        archive = Path(archive_value).expanduser()
        return archive if archive.is_absolute() else None
    share_value = str(payload.get("share") or "").strip()
    if not share_value:
        return None
    share = Path(share_value).expanduser()
    if not share.is_absolute():
        return None
    return share / "NovelFinderArchiveV1" / "archive"


def _completion_blockers(completion: dict[str, Any]) -> list[str]:
    reason = str(completion.get("reason") or "canonical_completion_not_confirmed")
    if reason != "canonical_completion_not_confirmed":
        return [reason]

    blockers: list[str] = []
    terminal_runs = {"complete", "completed", "done", "success", "passed", "published"}
    terminal_stages = {"complete", "completed", "done", "success", "passed", "skipped"}
    run_status = str(completion.get("run_status") or "unknown").casefold()
    if run_status not in terminal_runs:
        blockers.append(f"Execução: {_STATUS_LABELS.get(run_status, run_status)}")
    if run_status == "running":
        try:
            last_activity = float(completion.get("last_activity_epoch"))
            hours_since_update = int(max(0.0, time.time() - last_activity) // 3600)
            if hours_since_update:
                blockers.append(f"Sem atualização há {hours_since_update} h")
        except (TypeError, ValueError, OverflowError):
            pass

    incomplete = Counter(
        str(status or "unknown").casefold()
        for status in completion.get("stage_statuses", [])
        if str(status or "unknown").casefold() not in terminal_stages
    )
    for status, count in sorted(incomplete.items()):
        if status == "pending":
            blockers.append(f"Etapas pendentes: {count}")
        elif status == "running":
            blockers.append(f"Etapas em andamento: {count}")
        else:
            blockers.append(f"Etapas com estado {_STATUS_LABELS.get(status, status)}: {count}")
    return blockers or ["Conclusão canônica ainda não confirmada"]


def _project_preview(
    project_dir: Path,
    analyses_root: Path,
    archive_root: Path,
    catalog_path: Path,
) -> dict[str, Any]:
    completion = read_analysis_completion_state(project_dir)
    report: dict[str, Any]
    if not completion.get("eligible"):
        report = {
            "status": "BLOCKED",
            "reason": str(completion.get("reason") or "canonical_completion_not_confirmed"),
            "completion": completion,
        }
    else:
        try:
            report = archive_analysis_project(
                project_id=project_dir.name,
                analyses_root=analyses_root,
                archive_root=archive_root,
                catalog_path=catalog_path,
                destination_protected=False,
                dry_run=True,
            )
        except (OSError, ValueError) as exc:
            report = {
                "status": "BLOCKED",
                "reason": f"destination_or_source_unavailable:{type(exc).__name__}",
                "completion": completion,
            }

    plan = report.get("plan") if isinstance(report.get("plan"), dict) else {}
    completion = report.get("completion") if isinstance(report.get("completion"), dict) else completion
    reasons = list(plan.get("blockers") or [])
    if not reasons and report.get("reason"):
        reasons = _completion_blockers(completion)
    raw_status = str(completion.get("project_status") or "unknown").casefold()
    return {
        "project": project_dir.name,
        "state": _STATUS_LABELS.get(raw_status, raw_status or "Desconhecido"),
        "result": "Pronto para revisão" if report.get("status") == "DRY_RUN" else "Bloqueado",
        "files": int(plan.get("file_count") or 0),
        "bytes": int(plan.get("total_bytes") or 0),
        "idle_days": plan.get("idle_days"),
        "blockers": reasons,
    }


def build_read_only_preview(
    *,
    analyses_root: str | Path,
    archive_root: str | Path | None,
    catalog_path: str | Path,
) -> list[dict[str, Any]]:
    """Build a metadata-only preview without creating a destination or catalog."""
    analyses = Path(analyses_root)
    if not analyses.is_dir():
        return []
    if archive_root is None:
        return [
            {
                "project": "",
                "state": "Não verificado",
                "result": "Bloqueado",
                "files": 0,
                "bytes": 0,
                "idle_days": None,
                "blockers": ["Destino do worker não configurado"],
            }
        ]

    archive = Path(archive_root)
    catalog = Path(catalog_path)
    rows: list[dict[str, Any]] = []
    try:
        project_dirs = sorted(
            (entry for entry in analyses.iterdir() if entry.is_dir() and not entry.is_symlink()),
            key=lambda item: item.name.casefold(),
        )
    except OSError:
        return [
            {
                "project": "",
                "state": "Não verificado",
                "result": "Bloqueado",
                "files": 0,
                "bytes": 0,
                "idle_days": None,
                "blockers": ["Não foi possível listar os projetos locais"],
            }
        ]

    for project_dir in project_dirs:
        rows.append(_project_preview(project_dir, analyses, archive, catalog))
    return rows


def _format_bytes(value: int) -> str:
    size = float(max(0, value))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def render_project_archive_panel(
    st: Any,
    *,
    project_root: str | Path,
    analyses_root: str | Path,
    catalog_path: str | Path,
) -> None:
    """Render an explicitly triggered, preview-only archive workflow."""
    project_root = Path(project_root)
    analyses_root = Path(analyses_root)
    archive_root = configured_worker_archive_root(project_root)

    st.title("Arquivamento de projetos")
    st.caption("Visão integrada ao NovelFinder para preparar a transferência principal → NF-WORKER01.")
    st.warning(
        "Modo de simulação: esta tela só consulta metadados e o estado de conclusão. "
        "Não copia arquivos, não altera o worker e não remove a origem."
    )

    gate_metrics = st.columns(3)
    gate_metrics[0].metric("Destino configurado", "Sim" if archive_root else "Não")
    gate_metrics[1].metric("Proteção do worker", "Não verificada")
    gate_metrics[2].metric("Execução automática", "Desativada")
    st.caption("Esses indicadores não consultam a rede nem validam permissões no worker.")

    if archive_root is None:
        st.error("O destino do worker não está configurado; a simulação foi bloqueada.")
    else:
        st.caption(f"Destino previsto: {archive_root}")

    st.info(
        "Transferência real e liberação de espaço permanecem desativadas. "
        "Antes delas, é necessário corrigir e verificar as permissões do destino, "
        "a proteção da conexão e um teste de restauração."
    )

    scan = st.button(
        "Atualizar simulação",
        type="primary",
        icon=":material/refresh:",
        key="nf_project_archive_preview",
        disabled=archive_root is None,
    )
    if scan:
        with st.spinner("Conferindo estado dos projetos e preparando a prévia…"):
            st.session_state["nf_project_archive_preview_rows"] = build_read_only_preview(
                analyses_root=analyses_root,
                archive_root=archive_root,
                catalog_path=catalog_path,
            )

    st.button(
        "Transferir para o worker",
        icon=":material/cloud_upload:",
        disabled=True,
        help="Desativado até que as proteções e o teste de restauração sejam aprovados.",
        key="nf_project_archive_transfer_disabled",
    )
    st.button(
        "Liberar espaço na máquina principal",
        icon=":material/delete_sweep:",
        disabled=True,
        help="A origem só poderá ser removida após cópia verificada, catálogo e restauração testada.",
        key="nf_project_archive_delete_disabled",
    )

    rows = st.session_state.get("nf_project_archive_preview_rows")
    if rows is None:
        st.caption("A prévia ainda não foi executada.")
        return
    if not rows:
        st.success("Nenhuma pasta de análise foi encontrada.")
        return

    display_rows = [
        {
            "Projeto": row["project"] or "—",
            "Estado": row["state"],
            "Resultado": row["result"],
            "Arquivos": row["files"],
            "Tamanho previsto": _format_bytes(row["bytes"]),
            "Dias sem atividade": row["idle_days"] if row["idle_days"] is not None else "—",
            "Bloqueios": "; ".join(
                _BLOCKER_LABELS.get(reason, reason) for reason in row["blockers"]
            ) or "Nenhum",
        }
        for row in rows
    ]
    ready_count = sum(row["result"] == "Pronto para revisão" for row in rows)
    total_bytes = sum(int(row["bytes"]) for row in rows)
    metrics = st.columns(3)
    metrics[0].metric("Projetos", len(rows))
    metrics[1].metric("Prontos para revisão", ready_count)
    metrics[2].metric("Tamanho estimado", _format_bytes(total_bytes))
    st.dataframe(display_rows, hide_index=True, width="stretch")
