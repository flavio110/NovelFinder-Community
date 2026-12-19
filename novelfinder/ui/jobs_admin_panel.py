"""Read-only, session-paged view of the native administrative job projection."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from novelfinder.services.durable_job_lineage import CYCLE_ID_PATTERN, LINEAGE_VERSION

from novelfinder.services.durable_job_admin import (
    FILTER_STATES,
    ID,
    KIND,
    VERSION,
    JobsAdminError,
    list_jobs_admin,
)

SESSION_KEY = "nf_jobs_admin_view_v1"
STATES_KEY = "nf_jobs_admin_states"
KIND_KEY = "nf_jobs_admin_kind"
LIMIT_KEY = "nf_jobs_admin_limit"
REFRESH_KEY = "nf_jobs_admin_refresh"
PREVIOUS_KEY = "nf_jobs_admin_previous"
NEXT_KEY = "nf_jobs_admin_next"

STATE_LABELS = {
    "queued": "Na fila",
    "running": "Em execução",
    "paused": "Pausado",
    "waiting_resource": "Aguardando recursos",
    "complete": "Concluído na fila",
    "failed": "Falhou",
    "cancelled": "Cancelado",
    "other": "Estado desconhecido",
}
_GENERIC_ERROR = "Não foi possível consultar os jobs agora. Use Atualizar para tentar novamente."
_UNAVAILABLE = "A fila de jobs está indisponível nesta instalação. Use Atualizar para consultar novamente."
_FILTER_ERROR = "Confira os filtros e use Atualizar para iniciar uma nova consulta."
_ERROR_MESSAGES = {
    "ADMIN_INVALID_KIND_FILTER": "Tipo inválido. Use um identificador como translation ou dubbing.",
    "ADMIN_INVALID_STATE_FILTER": _FILTER_ERROR,
    "ADMIN_INVALID_LIMIT": _FILTER_ERROR,
    "ADMIN_INVALID_CURSOR": _FILTER_ERROR,
    "ADMIN_CURSOR_SCOPE_MISMATCH": _FILTER_ERROR,
    "ADMIN_QUERY_DEADLINE": "A consulta excedeu o prazo. Use Atualizar para tentar novamente.",
    "ADMIN_SCHEMA_UNSUPPORTED": "O formato da fila não é compatível com esta consulta.",
    "ADMIN_INVALID_METADATA": "A consulta encontrou metadados incompatíveis. Esta página não pôde ser exibida.",
}


def _stamp(value: Any, *, required: bool = False) -> str:
    if value is None and not required:
        return "Não informado"
    if type(value) is not str:
        raise ValueError("invalid public timestamp")
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None or stamp.utcoffset() != timezone.utc.utcoffset(stamp):
        raise ValueError("invalid public timezone")
    return stamp.strftime("%d/%m/%Y %H:%M:%S")


def _number(value: Any) -> str:
    if value is None:
        return "Não informado"
    if type(value) is not int or not 0 <= value <= 2**32 - 1:
        raise ValueError("invalid public integer")
    return str(value)


def _copy_cursor(cursor: dict[str, str] | None) -> dict[str, str] | None:
    if cursor is None:
        return None
    if type(cursor) is not dict or set(cursor) != {"version", "after_job_id", "filter_sha256"}:
        raise ValueError("invalid public cursor")
    after, checksum = cursor["after_job_id"], cursor["filter_sha256"]
    if (cursor["version"] != VERSION or type(after) is not str or not ID.fullmatch(after)
            or type(checksum) is not str or len(checksum) != 64
            or any(character not in "0123456789abcdef" for character in checksum)):
        raise ValueError("invalid public cursor")
    # Carry the received object unchanged; do not calculate a new boundary/hash.
    return deepcopy(cursor)


def _visible_links(record: dict[str, Any]) -> dict[str, str]:
    status, links = record["typed_links_status"], record["typed_links"]
    if status in ("schema_unavailable", "not_recorded"):
        if links != {}:
            raise ValueError("unexpected unrecorded links")
        return {"Registro de vínculos": "Indisponível" if status == "schema_unavailable" else "Não registrado",
                "Ciclo registrado": "Não registrado", "Substitui — declaração": "Não registrado"}
    if (status != "recorded" or type(links) is not dict
            or set(links) != {"version", "full_cycle_run_id", "supersedes_job_id"}
            or type(links["version"]) is not int or links["version"] != LINEAGE_VERSION):
        raise ValueError("unexpected typed links")
    cycle, predecessor = links["full_cycle_run_id"], links["supersedes_job_id"]
    if cycle is not None and (type(cycle) is not str or not CYCLE_ID_PATTERN.fullmatch(cycle)):
        raise ValueError("invalid public cycle")
    if predecessor is not None and (
            type(predecessor) is not str or not ID.fullmatch(predecessor)
            or predecessor == record["job_id"] or not predecessor.startswith(record["kind"] + "-")):
        raise ValueError("invalid public predecessor")
    return {"Registro de vínculos": "Registrado", "Ciclo registrado": cycle or "Não registrado",
            "Substitui — declaração": predecessor or "Não registrado"}


def _visible_row(record: dict[str, Any]) -> dict[str, str]:
    """Keep the display and its session cache restricted to reviewed fields."""
    job_id, kind, state = record["job_id"], record["kind"], record["state"]
    if (type(job_id) is not str or not ID.fullmatch(job_id)
            or type(kind) is not str or not KIND.fullmatch(kind)
            or type(state) is not str or state not in STATE_LABELS):
        raise ValueError("invalid public identifier")
    acknowledged = record["pause_acknowledged"]
    if acknowledged is not None and type(acknowledged) is not bool:
        raise ValueError("invalid public acknowledgement")
    stamps = record["timestamps_utc"]
    return {
        "ID": job_id,
        "Tipo": kind,
        "Estado": STATE_LABELS[state],
        "Tentativa": _number(record["attempt_version"]),
        "PID registrado": _number(record["worker_pid"]),
        "Pausa reconhecida": "Não informado" if acknowledged is None else "Sim" if acknowledged else "Não",
        "Criado (UTC)": _stamp(stamps["created_at"], required=True),
        "Atualizado (UTC)": _stamp(stamps["updated_at"], required=True),
        **_visible_links(record),
    }


def _visible_page(page: dict[str, Any], *, states: tuple[str, ...], kind: str | None,
                  limit: int) -> dict[str, Any]:
    """Validate the native version; never render a raw response or exception."""
    if (page["version"] != VERSION or page["read_only"] is not True
            or page["filters"] != {"states": list(states), "kind": kind}
            or page["limit"] != limit or page["order"] != "job_id_binary_ascending"
            or page["consistency"] != "one_read_transaction_per_page_not_cross_page_snapshot"
            or page["typed_links_status"] not in ("unavailable_in_reviewed_native_jobs_schema", "available_typed_columns")
            or page["reason_codes_status"] != "unavailable_in_reviewed_native_jobs_schema"
            or page["supersession"] != "not_inferred"
            or page["work_resolution"] != "not_assessed"
            or page["ownership"] != "not_verified"):
        raise ValueError("unexpected administrative contract")
    if page["status"] == "unavailable" and page.get("code") == "ADMIN_JOB_DB_MISSING":
        return {"status": "unavailable", "message": _UNAVAILABLE}
    items = page["items"]
    if (page["status"] != "ok" or type(items) is not list
            or type(page["returned"]) is not int or page["returned"] != len(items)
            or len(items) > limit or type(page["has_more"]) is not bool):
        raise ValueError("invalid administrative page")
    more, cursor = page["has_more"], page["next_cursor"]
    if (more and (not items or type(cursor) is not dict)) or (not more and cursor is not None):
        raise ValueError("invalid page continuation")
    allowed_link_states = ({"schema_unavailable"}
                           if page["typed_links_status"] == "unavailable_in_reviewed_native_jobs_schema"
                           else {"not_recorded", "recorded"})
    if any(record.get("typed_links_status") not in allowed_link_states for record in items):
        raise ValueError("inconsistent typed-link availability")
    rows = [_visible_row(record) for record in items]
    return {"status": "ready", "rows": rows, "returned": len(rows),
            "observed": _stamp(page["observed_utc"], required=True),
            "has_more": more, "next_cursor": _copy_cursor(cursor)}


def _read_page(project_root: Path | str, *, states: tuple[str, ...], kind: str | None,
               limit: int, cursor: dict[str, str] | None) -> dict[str, Any]:
    try:
        page = list_jobs_admin(project_root, states=states, kind=kind, limit=limit,
                               cursor=deepcopy(cursor))
        return _visible_page(page, states=states, kind=kind, limit=limit)
    except JobsAdminError as exc:
        return {"status": "error", "message": _ERROR_MESSAGES.get(str(exc), _GENERIC_ERROR)}
    except Exception:
        return {"status": "error", "message": _GENERIC_ERROR}


def _invalidate(state: dict[str, Any]) -> None:
    state["page"] = None
    state["loaded"] = False


def _refresh(session_state: Any) -> None:
    state = session_state.get(SESSION_KEY)
    if state is not None:
        state["cursor"] = None
        state["previous"] = []
        _invalidate(state)


def _previous(session_state: Any) -> None:
    state = session_state.get(SESSION_KEY)
    if state is not None and state["previous"]:
        state["cursor"] = state["previous"].pop()
        _invalidate(state)


def _next(session_state: Any) -> None:
    state = session_state.get(SESSION_KEY)
    page = state.get("page") if state is not None else None
    if page and page["status"] == "ready" and page["has_more"]:
        state["previous"].append(deepcopy(state["cursor"]))
        state["cursor"] = deepcopy(page["next_cursor"])
        _invalidate(state)


def render_jobs_admin_panel(st: Any, *, project_root: Path | str) -> None:
    """Render one cached page; callbacks only change this panel's session state.

    The caller supplies a trusted root. Opening the panel reads at most one
    page. Neutral Streamlit reruns reuse it, including errors/unavailability.
    Filter/root/limit changes and explicit navigation read one new page.
    """
    st.header("Jobs e pendências")
    st.caption("Consulte os estados registrados na fila e acompanhe as pausas.")
    filters = st.columns(3)
    selected = filters[0].multiselect(
        "Estados", options=list(FILTER_STATES), default=[], key=STATES_KEY,
        format_func=STATE_LABELS.__getitem__, placeholder="Todos os estados",
    )
    kind_text = filters[1].text_input(
        "Tipo", key=KIND_KEY, max_chars=48, placeholder="Todos os tipos",
        help="Exemplos: translation, dubbing ou multilingual.",
    )
    limit = filters[2].selectbox("Por página", (25, 50, 100), index=1, key=LIMIT_KEY)
    states = tuple(sorted(set(selected)))
    kind = kind_text.strip() or None
    try:
        root_key = str(Path(project_root).absolute())
    except (OSError, ValueError, TypeError):
        root_key = None
    binding = (VERSION, root_key, states, kind, limit)
    state = st.session_state.get(SESSION_KEY)
    if not isinstance(state, dict) or state.get("binding") != binding:
        state = {"binding": binding, "cursor": None, "previous": [],
                 "page": None, "loaded": False}
        st.session_state[SESSION_KEY] = state
    if not state["loaded"]:
        state["page"] = (_read_page(project_root, states=states, kind=kind, limit=limit,
                                     cursor=state["cursor"]) if root_key is not None
                         else {"status": "error", "message": _GENERIC_ERROR})
        state["loaded"] = True
    page = state["page"]
    buttons = st.columns(3)
    buttons[0].button("Atualizar", key=REFRESH_KEY, on_click=_refresh,
                      args=(st.session_state,), width="stretch")
    buttons[1].button("Anterior", key=PREVIOUS_KEY, disabled=not state["previous"],
                      on_click=_previous, args=(st.session_state,), width="stretch")
    buttons[2].button("Próxima", key=NEXT_KEY,
                      disabled=page["status"] != "ready" or not page.get("has_more", False),
                      on_click=_next, args=(st.session_state,), width="stretch")
    st.caption("Ordem por ID crescente. Cada página retrata o momento da consulta; a fila pode mudar entre páginas.")
    if page["status"] == "unavailable":
        st.warning(page["message"])
    elif page["status"] == "error":
        st.error(page["message"])
    else:
        st.caption(f"Página {len(state['previous']) + 1} · {page['returned']} job(s) nesta página · Consulta em {page['observed']} UTC.")
        if page["rows"]:
            st.dataframe(page["rows"], hide_index=True, width="stretch")
        elif state["previous"]:
            st.info("Nenhum job nesta página. A fila pode ter mudado; volte ou atualize a consulta.")
        else:
            st.info("Nenhum job encontrado com os filtros atuais.")
    st.caption("Ciclo e substituição mostram vínculos declarados pelo produtor. Um vínculo ausente continua desconhecido. A declaração de substituição não comprova que a pendência foi resolvida; causa, qualidade e publicação são verificadas no projeto.")
