from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import hashlib
import json
import math
import os
import re
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .completion_focus_a113 import focus_multiplier, load_focus
from .completion_store_a113 import CompletionStore, WorkItem, stable_id

VERSION = "A1.13.12.5.1-active-fullcycle-row-authority-discovery-2"

STATUS_KEYS = ("status", "state", "pipeline_status", "run_status", "stage_status", "result")
ERROR_KEYS = ("error", "error_text", "exception", "reason", "failure", "last_error")
STAGE_KEYS = ("stage", "step", "phase", "next", "next_stage", "current_stage")
PROJECT_KEYS = ("project_id", "video_id", "run_id", "task_id", "candidate_id", "id")
TITLE_KEYS = ("title", "name", "summary", "description")

TERMINAL_RAW = {
    "pass", "passed", "complete", "completed", "done", "success", "succeeded", "ok", "installed",
    "closed", "resolved", "no_recoverable_work", "active_complete",
}
RUNNING_RAW = {"running", "working", "in_progress", "processing", "learning", "training", "executing"}
READY_RAW = {"ready", "pending", "queued", "todo", "to_do", "waiting_to_run", "prepared", "eligible"}
BLOCKED_RAW = {"blocked", "fail_closed", "failed_closed", "paused", "resource_guard_pause", "stalled"}
FAILED_RAW = {"failed", "fail", "error", "crashed", "broken"}
REVIEW_RAW = {"review", "candidate", "candidate_only", "needs_review", "manual_review", "review_required"}
WAIT_RAW = {"waiting", "wait_external", "waiting_external", "external_blocked"}

EXTERNAL_MARKERS = (
    "credential", "token", "401", "403", "captcha", "rate limit", "quota", "billing", "payment",
    "unsupported source", "external", "account", "login", "authentication", "auth ", "api key",
)

DOMAIN_MARKERS = [
    ("cognitive", ("cognitive", "reasoning", "student", "qwen", "planner", "r2.5")),
    ("research", ("research", "resource_intelligence", "evidence", "r3.")),
    ("code", ("code_worker", "mutation", "evaluator", "source_candidate", "python")),
    ("dubbing", ("dubbing", "tts", "voice", "audio", "speaker")),
    ("translation", ("translation", "subtitle", "caption")),
    ("media", ("media", "video", "ffmpeg", "mkv", "render")),
    ("publishing", ("youtube", "vimeo", "publish", "seo", "upload")),
    ("infrastructure", ("boot", "docker", "searxng", "wsl", "scheduler", "worker", "autoresume")),
    ("training", ("train", "checkpoint", "lora", "dataset")),
]

STATE_EXPLANATIONS = {
    "done": "Concluído com evidência terminal encontrada.",
    "ready": "Pode avançar agora; há trabalho pendente e nenhuma trava dominante foi detectada.",
    "running": "Existe sinal de execução em andamento. O supervisor acompanha heartbeat/atualização para detectar travamento.",
    "failed": "Uma tentativa falhou. A próxima ação deve diagnosticar a causa antes de repetir a mesma estratégia.",
    "stalled": "O trabalho parece parado: continua aberto, mas não há progresso recente suficiente.",
    "blocked": "Existe uma trava interna ou dependência ainda não satisfeita.",
    "wait_external": "A continuação depende de algo externo, como credencial, quota, serviço, conta ou fonte indisponível.",
    "review": "Há candidato ou resultado parcial que precisa ser avaliado antes de avançar.",
    "verify_only": "Os artefatos parecem existir; o próximo passo é verificar e fechar, sem refazer processamento caro.",
    "retry": "Pode tentar novamente, mas a estratégia deve levar em conta falhas anteriores.",
    "discovered": "O item foi encontrado, mas ainda não há evidência suficiente para classificá-lo melhor.",
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _norm(value: Any) -> str:
    text = str(value or "").strip().casefold()
    text = re.sub(r"[^a-z0-9_./:-]+", "_", text)
    return text.strip("_")


def _short(value: Any, limit: int = 400) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:limit]


def _pick(data: dict[str, Any], keys: Iterable[str]) -> Any:
    for key in keys:
        value = data.get(key)
        if value not in (None, "", [], {}):
            return value
    return ""


def normalize_state(raw: Any, context: str = "") -> tuple[str, bool]:
    token = _norm(raw)
    low_context = str(context or "").casefold()
    external = any(marker in low_context for marker in EXTERNAL_MARKERS)
    if token in TERMINAL_RAW or token.startswith("pass") or token.startswith("complete"):
        return "done", external
    if token in RUNNING_RAW or token.startswith("running"):
        return "running", external
    if token in READY_RAW or token.startswith("ready"):
        return "ready", external
    if token in FAILED_RAW or token.startswith("error") or token.startswith("fail") and "closed" not in token:
        return ("wait_external" if external else "failed"), external
    if token in BLOCKED_RAW or "blocked" in token or "stalled" in token or "closed" in token:
        return ("wait_external" if external else ("stalled" if "stalled" in token else "blocked")), external
    if token in WAIT_RAW or token.startswith("wait"):
        return ("wait_external" if external else "blocked"), external
    if token in REVIEW_RAW or "review" in token or "candidate" in token:
        return "review", external
    if token == "not_due":
        return "discovered", external
    return "discovered", external


def infer_domain(*parts: Any) -> str:
    hay = " ".join(str(x or "") for x in parts).casefold()
    for domain, markers in DOMAIN_MARKERS:
        if any(marker in hay for marker in markers):
            return domain
    return "project"


def human_name(value: str) -> str:
    text = str(value or "").replace("_", " ").replace("-", " ").strip()
    text = re.sub(r"\s+", " ", text)
    return text[:120] or "Trabalho sem nome"


def work_description(domain: str, stage: str, source: str, metadata: dict[str, Any]) -> dict[str, str]:
    domain_text = {
        "cognitive": "Raciocínio e coordenação cognitiva do NovelFinder",
        "research": "Pesquisa, evidência e Resource Intelligence",
        "code": "Evolução e correção do código do NovelFinder",
        "dubbing": "Dublagem, voz e síntese de áudio",
        "translation": "Tradução e legendas",
        "media": "Processamento e montagem de mídia",
        "publishing": "Publicação e distribuição externa",
        "infrastructure": "Infraestrutura, inicialização, workers e recursos",
        "training": "Treino, checkpoint e aprendizado de modelos",
        "project": "Trabalho geral do projeto",
    }.get(domain, "Trabalho do projeto")
    stage_name = human_name(stage)
    what = f"{domain_text}. Esta entrada representa a etapa '{stage_name}'."
    why = (
        "É importante porque fechar etapas abertas reduz retrabalho e libera dependências posteriores. "
        "Quanto mais componentes dependem dela, maior deve ser a prioridade."
    )
    consequence = (
        "Se permanecer aberta, pode deixar módulos seguintes esperando, consumir ciclos do supervisor sem progresso "
        "ou fazer o sistema repetir diagnósticos que já deveriam estar fechados."
    )
    if domain == "publishing":
        why = "É importante para transformar processamento concluído em entrega/publicação real, sem perder trabalho já pronto."
        consequence = "Se ficar parado, o conteúdo pode estar pronto localmente mas nunca chegar ao destino final."
    elif domain == "code":
        why = "É importante porque uma correção estrutural pode desbloquear vários trabalhos que falham pela mesma causa."
        consequence = "Se ficar parado, erros idênticos podem continuar se repetindo em vários módulos e gastar recursos sem ganho."
    elif domain == "infrastructure":
        why = "É importante porque workers, filas e recursos determinam se os outros trabalhos conseguem realmente executar."
        consequence = "Se ficar parado, o NovelFinder pode parecer ocioso mesmo existindo trabalho útil esperando."
    elif domain == "training":
        why = "É importante porque melhora a capacidade própria do NovelFinder e pode reduzir dependência futura de modelos externos."
        consequence = "Se ficar parado, candidatos treinados não são avaliados/promovidos e o aprendizado acumulado não vira capacidade real."
    if metadata.get("external_dependency"):
        consequence += " Neste caso existe dependência externa; insistir cegamente pode desperdiçar tentativas ou dinheiro."
    return {"what": what, "why": why, "consequence": consequence, "source": source}


def _age_hours(path: Path) -> float:
    try:
        return max(0.0, (time.time() - path.stat().st_mtime) / 3600.0)
    except OSError:
        return 0.0


def _sqlite_timestamp_age_hours(value: Any) -> float:
    """Age of a SQLite CURRENT_TIMESTAMP/ISO timestamp in hours.

    The main .sqlite mtime is not authoritative when SQLite is using WAL.
    FullCycle rows already carry updated_at/started_at and those values follow
    the actual state transition, so discovery uses them for row freshness.
    """
    text = str(value or "").strip()
    if not text:
        return 0.0
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        else:
            parsed = parsed.astimezone(timezone.utc)
        return max(0.0, (datetime.now(timezone.utc) - parsed).total_seconds() / 3600.0)
    except Exception:
        return 0.0


def _fullcycle_select_active_run(run_rows: Iterable[dict[str, Any]], preferred_run_id: str = "") -> tuple[dict[str, Any], bool, int]:
    """Choose the authoritative non-terminal run, pinning the focused run when possible."""
    rows = [dict(row) for row in run_rows]
    active = [
        row for row in rows
        if _norm(row.get("status")) not in TERMINAL_RAW | {"cancelled", "obsolete"}
    ]
    preferred = str(preferred_run_id or "")
    if preferred:
        for row in active:
            if str(row.get("run_id") or "") == preferred:
                return row, True, len(active)
    return (active[0] if active else {}), False, len(active)


def _fullcycle_select_authoritative_stage(stage_rows: Iterable[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Return open rows, running rows, and the row that owns current runtime authority.

    A persisted running row outranks an earlier pending row. If nothing is running,
    the earliest open row by stage_order is selected.
    """
    open_rows: list[dict[str, Any]] = []
    for raw_row in stage_rows:
        item = dict(raw_row)
        raw = item.get("status") or item.get("_run_status") or "pending"
        normalized, _ = normalize_state(raw, item.get("error") or item.get("details") or "")
        token = _norm(raw)
        if normalized == "done" or token in {"cancelled", "obsolete", "skipped"}:
            continue
        item["_normalized_state"] = normalized
        open_rows.append(item)
    open_rows.sort(key=lambda row: int(row.get("stage_order") or 0))
    running_rows = [row for row in open_rows if str(row.get("_normalized_state") or "") == "running"]
    running_rows.sort(key=lambda row: int(row.get("stage_order") or 0))
    selected = running_rows[0] if running_rows else (open_rows[0] if open_rows else {})
    return open_rows, running_rows, selected


def _fullcycle_row_fingerprint(data: dict[str, Any], pending_stages: Iterable[str], running_stages: Iterable[str]) -> str:
    payload = {
        "run_id": str(data.get("run_id") or ""),
        "stage": str(data.get("stage") or ""),
        "raw_state": str(data.get("status") or data.get("_run_status") or "pending"),
        "attempts": int(data.get("attempts") or 0),
        "updated_at": str(data.get("updated_at") or ""),
        "started_at": str(data.get("started_at") or ""),
        "completed_at": str(data.get("completed_at") or ""),
        "error": _short(data.get("error") or data.get("details") or "", 1200),
        "pending_stages": list(pending_stages),
        "running_stages": list(running_stages),
    }
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8", "replace")
    ).hexdigest()


def priority_score(*, state: str, domain: str, age_hours: float, attempts: int, external: bool, focus_mul: float) -> tuple[float, dict[str, float]]:
    state_weight = {
        "failed": 0.95, "stalled": 0.92, "ready": 0.88, "verify_only": 0.84, "retry": 0.82,
        "blocked": 0.70, "review": 0.62, "wait_external": 0.35, "running": 0.30, "discovered": 0.45, "done": 0.0,
    }.get(state, 0.45)
    impact = {
        "infrastructure": 0.96, "code": 0.94, "cognitive": 0.92, "research": 0.82, "training": 0.78,
        "dubbing": 0.72, "translation": 0.68, "media": 0.70, "publishing": 0.62, "project": 0.60,
    }.get(domain, 0.60)
    age = min(1.0, math.log1p(max(0.0, age_hours)) / math.log(1 + 24 * 14))
    success = max(0.25, 0.88 - min(0.55, attempts * 0.11))
    retry_penalty = policy_dynamic_value('dyn_6bdd8698f7d598f2f4853afd', 1.0 + min(1.5, attempts * 0.22))
    external_penalty = 1.55 if external else 1.0
    raw = 100.0 * ((state_weight * 0.35) + (impact * 0.38) + (age * 0.15) + (success * 0.12))
    score = raw * max(0.1, focus_mul) / (retry_penalty * external_penalty)
    return round(min(999.0, score), 3), {
        "state_weight": round(state_weight, 3), "impact": round(impact, 3), "age": round(age, 3),
        "success_prior": round(success, 3), "retry_penalty": round(retry_penalty, 3),
        "external_penalty": round(external_penalty, 3), "focus_multiplier": round(focus_mul, 3),
    }


def _discovery_limit_floor():
    value = policy_site_value(
        'legacy.novelfinder.services.completion_discovery_a113.limit.L275',
        'site_795ec7eac10b37ce5fb96eec',
        expected_type=int,
    )
    if os.getenv("NOVELFINDER_CODEX_AUTORUN", "").strip() == "1":
        return 0
    return value


def _has_scalar_status(node: Any) -> bool:
    if not isinstance(node, dict):
        return False
    for key in STATUS_KEYS:
        if key not in node:
            continue
        value = node.get(key)
        if value is None or isinstance(value, (dict, list, tuple, set)):
            continue
        return True
    return False


def _iter_json_objects(value: Any, prefix: str = "", depth: int = 0, limit: int = 10) -> Iterable[tuple[str, dict[str, Any]]]:
    floor = _discovery_limit_floor()
    remaining = [max(0, int(limit))]

    def walk(node: Any, node_prefix: str, node_depth: int):
        if node_depth > 5 or remaining[0] <= floor:
            return
        if isinstance(node, dict):
            if _has_scalar_status(node):
                yield node_prefix, node
                remaining[0] -= 1
                if remaining[0] <= floor:
                    return
            for key, item in node.items():
                if remaining[0] <= floor:
                    break
                if isinstance(item, (dict, list)):
                    child_prefix = f"{node_prefix}.{key}" if node_prefix else str(key)
                    yield from walk(item, child_prefix, node_depth + 1)
        elif isinstance(node, list):
            for idx, item in enumerate(node[:30]):
                if remaining[0] <= floor:
                    break
                if isinstance(item, (dict, list)):
                    yield from walk(item, f"{node_prefix}[{idx}]", node_depth + 1)

    yield from walk(value, prefix, depth)


class CompletionDiscovery:
    def __init__(self, root: Path | str, store: CompletionStore) -> None:
        self.root = Path(root)
        self.store = store
        self.focus = load_focus(self.root)

    def scan(self, max_json_files: int = 1600, max_sqlite_files: int = 120) -> dict[str, Any]:
        found = 0
        changed_files = 0
        sources: list[str] = []
        self.scan_stats = {
            "self_generated_skipped": 0,
            "scheduler_not_due_skipped": 0,
            "historical_mirror_skipped": 0,
            "historical_items_discounted": 0,
            "historical_archive_dirs_skipped": 0,
            "terminal_envelopes_suppressed": 0,
            "source_items_retired": 0,
            "array_entries_collapsed": 0,
            "fullcycle_old_runs_ignored": 0,
            "fullcycle_stages_collapsed": 0,
            "fullcycle_json_shadowed": 0,
            "superseded_media_manifest_skipped": 0,
            "activated_resource_handoff_skipped": 0,
            "fullcycle_focus_source_pinned": 0,
            "fullcycle_focus_run_pinned": 0,
            "fullcycle_running_stage_selected": 0,
            "fullcycle_running_generic_stale_exempted": 0,
        }
        for path in self._candidate_json_files(max_json_files):
            activation_reason = self._activated_resource_handoff(path)
            if activation_reason:
                retired = self.store.reconcile_source(str(path), set(), reason=activation_reason)
                self.scan_stats["source_items_retired"] += retired
                self.scan_stats["activated_resource_handoff_skipped"] += 1
                continue
            authority = self._fullcycle_authority_for_json(path)
            if authority is not None:
                retired = self.store.reconcile_source(
                    str(path), set(), reason=f"shadowed_by_authoritative_fullcycle:{authority}"
                )
                self.scan_stats["source_items_retired"] += retired
                self.scan_stats["fullcycle_json_shadowed"] += 1
                continue
            superseding = self._newer_published_media_for_manifest(path)
            if superseding is not None:
                retired = self.store.reconcile_source(
                    str(path), set(), reason=f"superseded_by_newer_published_media:{superseding}"
                )
                self.scan_stats["source_items_retired"] += retired
                self.scan_stats["superseded_media_manifest_skipped"] += 1
                continue
            changed, digest = self.store.file_changed(path)
            if not changed:
                continue
            changed_files += 1
            count = self._scan_json(path, digest)
            found += count
            if count:
                sources.append(str(path))
        sqlite_count = 0
        for path in self._candidate_sqlite_files(max_sqlite_files):
            count = self._scan_full_cycle_sqlite(path)
            sqlite_count += count
            if count:
                sources.append(str(path))
        found += sqlite_count
        # Ponte de engenharia (A1.13.x): testes falhando -> itens code_fix com
        # alvo .py real. READ-ONLY sobre código (só lê um junit já gerado);
        # no-op enquanto o junit não existe (o produtor throttled/gated pelo
        # autorun é quem o gera, só com recursos livres). Nunca aplica nada --
        # a aplicação continua atrás do activation_authority (desligado).
        try:
            from .completion_signal_bridge_a113 import scan_test_signals
            _junit = self.root / "data" / "diagnostics" / "a113_completion" / "pytest_signals_latest.xml"
            _eng_count, _eng_sources = scan_test_signals(self.root, self.store, _junit)
            found += _eng_count
            sources.extend(_eng_sources)
        except Exception:
            pass
        self._mark_stale_running()
        summary = {
            "version": VERSION,
            "scanned_at": _utc_now(),
            "changed_json_files": changed_files,
            "discovered_or_updated": found,
            "counts": self.store.counts(),
            "open_count": self.store.open_count(),
            "sources_with_work": sources[:80],
            "hygiene": dict(self.scan_stats),
        }
        self._write_snapshot(summary)
        return summary


    def _activated_resource_handoff(self, path: Path) -> str:
        """Suppress old resource-activation handoffs once A1.13.9 has bridged them.

        The source file is not modified. Only the derived A1.13 work item is
        retired when the new activation report proves both the installed mesh
        and the runtime compute broker are present.
        """
        if path.name.casefold() != "zero_cost_compute_mesh_r451_handoff.json":
            return ""
        report_dir = self.root / "data" / "diagnostics" / "a113_completion"
        report_paths = (
            report_dir / "resource_activation_latest.json",
            report_dir / "resource_activation_a1139.json",
            report_dir / "resource_activation_a1138.json",
        )
        for report_path in report_paths:
            if not report_path.is_file():
                continue
            try:
                report = json.loads(report_path.read_text(encoding="utf-8-sig"))
                components = dict(report.get("components") or {})
                mesh = dict(components.get("zero_cost_compute_mesh") or {})
                broker = dict(components.get("resource_compute_broker") or {})
                if str(mesh.get("status") or "") == "ACTIVE_BRIDGE_READY" and str(broker.get("status") or "") == "ACTIVE_BRIDGE_READY":
                    return "superseded_by_a1139_resource_activation_bridge"
            except Exception:
                continue
        return ""

    def _fullcycle_authority_for_json(self, path: Path) -> Path | None:
        """Return sibling FullCycle DB when this JSON is only a derived mirror.

        A1.13.5 deliberately keeps this allowlist narrow. We shadow only known
        FullCycle outputs, never arbitrary analysis JSON. The SQLite source is the
        durable execution authority because it carries run identity/stage order.
        """
        names = {
            "full_cycle_report.json",
            "full_cycle_state.json",
            "full_cycle_latest.json",
            "unified_media_manifest.json",
        }
        if path.name.casefold() not in names:
            return None
        analyses = self.root / "data" / "analyses"
        try:
            rel = path.relative_to(analyses)
        except Exception:
            return None
        if not rel.parts:
            return None
        project_root = analyses / rel.parts[0]
        for name in ("full_cycle.sqlite", "full_cycle.sqlite3"):
            candidate = project_root / name
            if candidate.is_file():
                return candidate
        return None

    def _newer_published_media_for_manifest(self, path: Path) -> Path | None:
        """Return a newer final published video that supersedes an old failed manifest.

        This does not guess from filenames alone: the artifact must belong to the
        same project, live under data/published_videos/<project>, be a final-size
        video, and have a modification time newer than the analysis manifest.
        """
        if path.name.casefold() != "unified_media_manifest.json":
            return None
        analyses = self.root / "data" / "analyses"
        try:
            rel = path.relative_to(analyses)
        except Exception:
            return None
        if not rel.parts:
            return None
        project_id = rel.parts[0]
        published = policy_dynamic_value('dyn_cb6cb9b029d18bf828991e75', self.root / "data" / "published_videos" / project_id)
        if not published.is_dir():
            return None
        try:
            manifest_mtime = path.stat().st_mtime
        except OSError:
            return None
        bad_tokens = ("partial", "temp", "tmp", "invalid", "concat", "chunk", "preview")
        candidates: list[Path] = []
        for candidate in published.rglob("*"):
            try:
                if not candidate.is_file() or candidate.suffix.casefold() not in {".mp4", ".mkv", ".webm", ".mov"}:
                    continue
                low = candidate.name.casefold()
                if any(token in low for token in bad_tokens):
                    continue
                stat = candidate.stat()
                if stat.st_size < 1024 * 1024:
                    continue
                if stat.st_mtime <= manifest_mtime + 1.0:
                    continue
                candidates.append(candidate)
            except OSError:
                continue
        if not candidates:
            return None
        return max(candidates, key=lambda x: x.stat().st_mtime)

    def _control_output_path(self, path: Path) -> bool:
        try:
            rel = path.relative_to(self.root).as_posix().casefold()
        except Exception:
            rel = path.as_posix().casefold()
        exact = {
            "data/project_state/current_state.json",
            "data/project_state/open_issues.json",
            "data/work_control/a113_focus.json",
            "data/work_control/sovereign_runtime/status.json",
            "data/diagnostics/interface/streamlit_supervisor.json",
            "data/diagnostics/post_360_runtime_integration_current.json",
            "data/diagnostics/post_360_runtime_integration.json",
            "data/learning/continuous_learning_state.json",
            "data/logs/novelfinder-boot-status.json",
            "data/runtime/windows_autostart_r42_status.json",
        }
        if rel.startswith("data/runtime/physical_cognitive/diarization/"):
            name = path.name.casefold()
            if name.endswith((".request.json", ".result.json", ".heartbeat.json")):
                return True
            if name.endswith(".state.json"):
                try:
                    states = [candidate for candidate in path.parent.glob("*.state.json") if candidate.is_file()]
                    newest = max(states, key=lambda candidate: candidate.stat().st_mtime) if states else path
                    if path.resolve() != newest.resolve():
                        return True
                except Exception:
                    pass
                try:
                    payload = json.loads(path.read_text(encoding="utf-8-sig"))
                except Exception:
                    payload = {}
                if isinstance(payload, dict) and str(payload.get("state") or "").strip().casefold() == "failed_nonfatal":
                    return True
        if rel.endswith(("/authority_candidate_reconciled_latest.json", "/authority_candidate_latest.json")):
            try:
                payload = json.loads(path.read_text(encoding="utf-8-sig"))
            except Exception:
                payload = {}
            if isinstance(payload, dict):
                state = str(payload.get("status") or payload.get("state") or "").strip().upper()
                if bool(payload.get("candidate_only")) and state in {"EVIDENCE_INSUFFICIENT", "INCONCLUSIVE", "CANDIDATE_AVAILABLE"} and not bool(payload.get("live_route_modified")):
                    return True
            if rel.endswith("/authority_candidate_reconciled_latest.json"):
                return True
        return (
            rel in exact
            or rel.startswith("data/diagnostics/a113_completion/")
            or rel.startswith("data/diagnostics/a11313a_codex_solo/")
            or rel.startswith("data/work_control/a11313a_codex_solo/")
            or rel.startswith("data/work_control/a113_dispatch_inbox/")
            or rel.startswith("data/logs/startup_once/")
            or rel.startswith("data/canaries/")
            or rel.startswith("data/engineering_nervous_system/ai_fabric/")
            or rel.startswith("data/diagnostics/stable_101_")
            or rel.startswith("data/diagnostics/resource_provider_")
        )

    def _historical_boot_snapshot(self, path: Path) -> bool:
        low = path.as_posix().casefold()
        return "/diagnostics/historico/" in low and path.name.casefold().startswith("boot_guardian_report")

    def _candidate_json_files(self, limit: int) -> list[Path]:
        roots = [self.root / "data", self.root / "diagnostics", self.root / "reports"]
        paths: list[Path] = []
        blocked_names = {
            "cache", "models", "backups", "recovery", "downloads", "media", "tmp", "temp",
            "site-packages", "hf_cache", "global_web_cache", "a113_dispatch_inbox",
        }
        for base in roots:
            if not base.exists():
                continue
            for dirpath, dirnames, filenames in os.walk(base):
                try:
                    relative_parts = Path(dirpath).relative_to(base).parts
                except Exception:
                    relative_parts = ()
                if any(part.casefold() == "historico" for part in relative_parts):
                    self.scan_stats["historical_archive_dirs_skipped"] += 1
                    dirnames[:] = []
                    continue
                if any(part.casefold() in blocked_names or part.casefold().endswith("_cache") for part in relative_parts):
                    dirnames[:] = []
                    continue
                # A1.13 diagnostics are derived outputs and must never become new work.
                dirnames[:] = [
                    d for d in dirnames
                    if d.casefold() not in blocked_names
                    and not d.casefold().endswith("_cache")
                    and not (Path(dirpath).name.casefold() == "diagnostics" and d.casefold() in {"a113_completion", "a11313a_codex_solo"})
                    and not (Path(dirpath).name.casefold() == "work_control" and d.casefold() == "a11313a_codex_solo")
                ]
                for filename in filenames:
                    if not filename.lower().endswith(".json"):
                        continue
                    path = Path(dirpath) / filename
                    if self._control_output_path(path) or self._historical_boot_snapshot(path):
                        self.scan_stats["self_generated_skipped"] += int(self._control_output_path(path))
                        self.scan_stats["historical_mirror_skipped"] += int(self._historical_boot_snapshot(path))
                        continue
                    try:
                        if path.stat().st_size <= 8 * 1024 * 1024:
                            paths.append(path)
                    except OSError:
                        pass
        try:
            for path in self.root.glob("*.json"):
                name = path.name.casefold()
                if any(k in name for k in ("latest", "state", "handoff", "report", "result", "install")):
                    if not self._control_output_path(path):
                        paths.append(path)
        except OSError:
            pass
        unique = {str(p.resolve() if p.exists() else p): p for p in paths}
        return sorted(unique.values(), key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True)[: max(10, int(limit))]

    def _candidate_sqlite_files(self, limit: int) -> list[Path]:
        """Return SQLite candidates while pinning the active FullCycle focus source.

        A1.13.12.3 invariant: an authoritative FullCycle database that owns the
        current focus must never disappear merely because more than `limit` newer
        SQLite files exist.  The focus may temporarily be terminal in the derived
        index; its source DB remains the authority until that DB proves the run is
        terminal.
        """
        base = self.root / "data"
        paths: list[Path] = []
        if base.exists():
            for pattern in ("*.sqlite", "*.sqlite3", "*.db"):
                paths.extend(base.rglob(pattern))
        paths = [
            p for p in paths
            if "backup" not in str(p).casefold()
            and "recovery" not in {part.casefold() for part in p.parts}
        ]
        paths.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True)

        pinned: Path | None = None
        try:
            focus_work_id = str(self.focus.get("work_id") or "")
            if self.focus.get("enabled") and focus_work_id:
                focused = self.store.get(focus_work_id)
                meta = dict(focused.get("metadata") or {}) if focused else {}
                source = Path(str(focused.get("source") or "")) if focused else Path()
                if (
                    focused
                    and str(meta.get("source_authority") or "") == "authoritative_full_cycle"
                    and source.suffix.casefold() in {".sqlite", ".sqlite3", ".db"}
                    and source.is_file()
                ):
                    pinned = source
        except Exception:
            pinned = None

        cap = policy_dynamic_value('dyn_2960efbac344ff97a5e61da9', max(10, int(limit)))
        if pinned is None:
            return paths[:cap]

        try:
            pinned_key = str(pinned.resolve()).casefold()
        except Exception:
            pinned_key = str(pinned).casefold()
        others: list[Path] = []
        for candidate in paths:
            try:
                key = str(candidate.resolve()).casefold()
            except Exception:
                key = str(candidate).casefold()
            if key != pinned_key:
                others.append(candidate)
        if hasattr(self, "scan_stats"):
            self.scan_stats["fullcycle_focus_source_pinned"] = 1
        return [pinned, *others[: max(0, cap - 1)]]

    def _scan_json(self, path: Path, digest: str) -> int:
        # SCAN_JSON_SELF_INITIALIZING_STATS
        # _scan_json() may run directly from diagnostics/tests as well
        # as through scan(); therefore it owns initialization of every
        # numeric telemetry counter that it increments.
        scan_stats = getattr(self, "scan_stats", None)
        if not isinstance(scan_stats, dict):
            scan_stats = {}
            self.scan_stats = scan_stats
        for _scan_stat_key in ('array_entries_collapsed', 'evidence_leaves_suppressed', 'scheduler_not_due_skipped', 'source_items_retired', 'terminal_envelopes_suppressed'):
            scan_stats.setdefault(_scan_stat_key, 0)

        try:
            payload = json.loads(path.read_text(encoding="utf-8-sig"))
        except Exception:
            # Never retire items from a source that could not be read reliably.
            return 0

        raw_candidates: list[dict[str, Any]] = []
        iterator: Iterable[tuple[str, dict[str, Any]]]
        if isinstance(payload, dict):
            root_raw = _pick(payload, STATUS_KEYS)
            root_state, _ = normalize_state(root_raw, json.dumps(payload, ensure_ascii=False)[:2500]) if root_raw not in (None, "") else ("", False)
            if root_state == "done":
                # A terminal report is an authority envelope: nested failed trials,
                # samples and historical attempts are evidence, not live work.
                iterator = [("", payload)]
                self.scan_stats["terminal_envelopes_suppressed"] += 1
            else:
                iterator = _iter_json_objects(payload, limit=300)
        else:
            iterator = _iter_json_objects(payload, limit=300)

        for obj_path, data in iterator:
            # Evidence leaves describe a parent operation; they are not
            # independent backlog work. Keep them in the source JSON as
            # evidence, but do not materialize one WorkItem per leaf.
            path_norm = str(obj_path or "").replace("\\", "/").casefold()
            evidence_leaf = (
                path_norm.endswith(".details")
                or re.search(r"(?:^|\.)claims\.[^.\[\]]+$", path_norm) is not None
            )

            # candidate_receipt.json is itself the candidate/review envelope.
            # planner_provider and code_provider are evidence describing how
            # that candidate was produced; they are not independent work.
            candidate_receipt_child = (
                path.name.casefold() in {
                    "candidate_receipt.json",
                    "expired_candidate_receipt.json",
                    "expired_receipt.json",
                }
                and path_norm in {
                    "planner_provider",
                    "code_provider",
                }
            )

            if candidate_receipt_child:
                scan_stats = getattr(self, "scan_stats", None)
                if not isinstance(scan_stats, dict):
                    scan_stats = {}
                    self.scan_stats = scan_stats
                scan_stats.setdefault(
                    "candidate_receipt_children_suppressed",
                    0,
                )
                scan_stats[
                    "candidate_receipt_children_suppressed"
                ] += 1
                continue
            if evidence_leaf:
                # _scan_json() is also usable directly in diagnostics/tests.
                # Do not assume the outer scan() lifecycle already created
                # the per-scan telemetry dictionary.
                scan_stats = getattr(self, "scan_stats", None)
                if not isinstance(scan_stats, dict):
                    scan_stats = {}
                    self.scan_stats = scan_stats
                scan_stats.setdefault("evidence_leaves_suppressed", 0)
                scan_stats["evidence_leaves_suppressed"] += 1
                continue

            raw_state = _pick(data, STATUS_KEYS)
            if raw_state in (None, ""):
                continue
            if _norm(raw_state) == "not_due":
                self.scan_stats["scheduler_not_due_skipped"] += 1
                continue
            error = _short(_pick(data, ERROR_KEYS), 1200)
            stage = _short(_pick(data, STAGE_KEYS), 160)
            project = _short(_pick(data, PROJECT_KEYS), 160)
            title = _short(_pick(data, TITLE_KEYS), 180)
            context = " ".join([str(path), obj_path, stage, project, title, error, json.dumps(data, ensure_ascii=False)[:2500]])
            state, external = normalize_state(raw_state, context)
            if state == "done":
                if obj_path and not any(k in path.name.casefold() for k in ("handoff", "latest", "state", "result", "install", "report")):
                    continue
            attempts = 0
            for key in ("attempt", "attempts", "attempt_count", "retry_count"):
                try:
                    attempts = max(attempts, int(data.get(key) or 0))
                except Exception:
                    pass
            array_match = re.match(r"^(.*?)(trials|attempts|history|events|samples)\[\d+\](.*)$", obj_path or "", re.I)
            error_sig = hashlib.sha256(error.encode("utf-8", "replace")).hexdigest()[:16] if error else "noerror"
            if array_match:
                group_path = f"{array_match.group(1)}{array_match.group(2)}[*]{array_match.group(3)}"
                group_key = "|".join([group_path, _norm(raw_state), _norm(stage), error_sig])
            else:
                group_path = obj_path or "root"
                group_key = group_path
            raw_candidates.append({
                "obj_path": obj_path, "group_path": group_path, "group_key": group_key,
                "data": data, "raw_state": raw_state, "error": error, "stage": stage,
                "project": project, "title": title, "state": state, "external": external,
                "attempts": attempts,
            })

        groups: dict[str, list[dict[str, Any]]] = {}
        for row in raw_candidates:
            groups.setdefault(str(row["group_key"]), []).append(row)
        self.scan_stats["array_entries_collapsed"] += max(0, len(raw_candidates) - len(groups))

        count = 0
        seen_ids: set[str] = set()
        for group_key, members in list(groups.items())[:32]:
            row = sorted(members, key=lambda x: int(x.get("attempts") or 0))[-1]
            data = dict(row["data"])
            raw_state = row["raw_state"]
            error = str(row["error"] or "")
            stage = str(row["stage"] or "")
            project = str(row["project"] or "")
            title = str(row["title"] or "")
            state = str(row["state"] or "discovered")
            external = bool(row["external"])
            attempts = max(int(x.get("attempts") or 0) for x in members)
            source_key = str(row["group_path"] or "root")
            domain = infer_domain(path, source_key, stage, title)
            work_id = stable_id("json", str(path.relative_to(self.root) if path.is_relative_to(self.root) else path), source_key, project, stage, hashlib.sha256(error.encode("utf-8", "replace")).hexdigest()[:16] if error else "")
            seen_ids.add(work_id)
            focus_mul = focus_multiplier(self.focus, work_id)
            score, factors = priority_score(
                state=state, domain=domain, age_hours=_age_hours(path), attempts=attempts, external=external, focus_mul=focus_mul
            )
            descriptions = work_description(domain, stage or title or path.stem, str(path), {"external_dependency": external})
            error_hash = hashlib.sha256(error.encode("utf-8", "replace")).hexdigest() if error else ""
            summary = title or f"{human_name(stage or path.stem)} — {human_name(project)}"
            metadata = {
                "raw_state": raw_state,
                "json_path": source_key,
                "json_paths_collapsed": [str(x.get("obj_path") or "root") for x in members[:12]],
                "collapsed_entry_count": len(members),
                "source_authority": "current_json",
                "source_mtime": path.stat().st_mtime if path.exists() else 0,
                "source_age_hours": round(_age_hours(path), 2),
                "priority_factors": factors,
                "historical_priority_multiplier": 1.0,
                "state_explanation": STATE_EXPLANATIONS.get(state, "Estado observado pelo supervisor."),
                "what": descriptions["what"],
                "why": descriptions["why"],
                "consequence": descriptions["consequence"],
                "external_dependency": external,
                "raw_excerpt": self._safe_excerpt(data),
            }
            self.store.upsert(WorkItem(
                work_id=work_id, domain=domain, project_id=project, stage=stage or source_key, state=state,
                priority=score, source=str(path), summary=summary[:300], error_hash=error_hash, error_text=error,
                attempts=attempts, external_dependency=external, input_fingerprint=digest, metadata=metadata,
            ))
            count += 1
        retired = self.store.reconcile_source(str(path), seen_ids, reason="json_source_reconciled")
        self.scan_stats["source_items_retired"] += retired
        return count

    @staticmethod
    def _safe_excerpt(data: dict[str, Any]) -> dict[str, Any]:
        safe: dict[str, Any] = {}
        for key, value in data.items():
            low = str(key).casefold()
            if any(secret in low for secret in ("token", "secret", "password", "credential", "api_key", "apikey")):
                safe[key] = "<REDACTED>"
                continue
            if isinstance(value, (str, int, float, bool)) or value is None:
                safe[key] = _short(value, 500) if isinstance(value, str) else value
        return safe

    def _scan_full_cycle_sqlite(self, path: Path) -> int:
        """Project one authoritative stage from the active FullCycle run.

        A1.13.12.5 rules:
        - keep the exact focused run when that run is still non-terminal;
        - among open stages, a real `running` row owns authority over earlier
          `pending` rows because later work cannot be stolen by stale ordering;
        - terminal variants such as complete_with_warning are filtered using the
          same state normalizer instead of a short SQL literal list;
        - row timestamps/fingerprint are authoritative under SQLite WAL.
        """
        conn: sqlite3.Connection | None = None
        read_ok = False
        selected_run: dict[str, Any] = {}
        stage_rows: list[sqlite3.Row] = []
        try:
            conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=1.0)
            conn.row_factory = sqlite3.Row
            tables = {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if not {"full_cycle_runs", "full_cycle_stages"}.issubset(tables):
                return 0
            all_runs = conn.execute(
                "SELECT * FROM full_cycle_runs ORDER BY updated_at DESC, created_at DESC LIMIT 50"
            ).fetchall()
            read_ok = True
            if not all_runs:
                retired = self.store.reconcile_source(str(path), set(), reason="fullcycle_source_empty")
                self.scan_stats["source_items_retired"] += retired
                return 0

            preferred_run_id = ""
            try:
                focus_work_id = str(self.focus.get("work_id") or "")
                focused = self.store.get(focus_work_id) if self.focus.get("enabled") and focus_work_id else {}
                focused_meta = dict(focused.get("metadata") or {}) if focused else {}
                if (
                    focused
                    and str(focused.get("source") or "").casefold() == str(path).casefold()
                    and str(focused_meta.get("source_authority") or "") == "authoritative_full_cycle"
                ):
                    preferred_run_id = str(focused_meta.get("full_cycle_run_id") or "")
            except Exception:
                preferred_run_id = ""

            selected_run, run_pinned, active_run_count = _fullcycle_select_active_run(
                (dict(row) for row in all_runs), preferred_run_id
            )
            if run_pinned:
                self.scan_stats["fullcycle_focus_run_pinned"] += 1
            self.scan_stats["fullcycle_old_runs_ignored"] += max(0, len(all_runs) - 1)
            if not selected_run:
                retired = self.store.reconcile_source(str(path), set(), reason="fullcycle_no_active_run")
                self.scan_stats["source_items_retired"] += retired
                return 0

            run_id = str(selected_run.get("run_id") or "")
            stage_rows = conn.execute(
                """
                SELECT s.*, r.video_id AS _video_id, r.status AS _run_status, r.profile_json AS _profile_json,
                       r.updated_at AS _run_updated_at
                FROM full_cycle_stages s JOIN full_cycle_runs r ON r.run_id=s.run_id
                WHERE s.run_id=?
                ORDER BY s.stage_order ASC
                """,
                (run_id,),
            ).fetchall()
        except Exception:
            return 0
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
        if not read_ok:
            return 0

        open_rows, running_rows, data = _fullcycle_select_authoritative_stage(dict(row) for row in stage_rows)

        if not open_rows:
            retired = self.store.reconcile_source(str(path), set(), reason="fullcycle_no_open_stage")
            self.scan_stats["source_items_retired"] += retired
            return 0

        if running_rows:
            self.scan_stats["fullcycle_running_stage_selected"] += 1

        # One derived work item represents the current authority.  Keep every open
        # stage in metadata for visibility while allowing the live row to own focus.
        self.scan_stats["fullcycle_stages_collapsed"] += max(0, len(open_rows) - 1)
        pending_stages = [str(row.get("stage") or "") for row in open_rows]
        running_stages = [str(row.get("stage") or "") for row in running_rows]
        raw_state = data.get("status") or data.get("_run_status") or "pending"
        error = _short(data.get("error") or data.get("details") or "", 1200)
        stage = str(data.get("stage") or "")
        video_id = str(data.get("_video_id") or "")
        run_id = str(data.get("run_id") or "")
        project = video_id or run_id
        state, external = normalize_state(raw_state, error)
        domain = infer_domain(stage, project, path)
        work_id = stable_id("fullcycle", str(path), run_id, stage)
        focus_mul = focus_multiplier(self.focus, work_id)
        stage_age_hours = _sqlite_timestamp_age_hours(
            data.get("updated_at") or data.get("started_at") or data.get("_run_updated_at")
        )
        score, factors = priority_score(
            state=state, domain=domain, age_hours=stage_age_hours, attempts=int(data.get("attempts") or 0),
            external=external, focus_mul=focus_mul
        )
        descriptions = work_description(domain, stage, str(path), {"external_dependency": external})
        input_fingerprint = _fullcycle_row_fingerprint(data, pending_stages, running_stages)
        self.store.upsert(WorkItem(
            work_id=work_id, domain=domain, project_id=project, stage=stage, state=state, priority=score,
            source=str(path), summary=f"{human_name(stage)} — {project}", error_text=error,
            error_hash=hashlib.sha256(error.encode("utf-8", "replace")).hexdigest() if error else "",
            attempts=int(data.get("attempts") or 0), external_dependency=external,
            input_fingerprint=input_fingerprint,
            metadata={
                "raw_state": raw_state,
                "full_cycle_run_id": run_id,
                "full_cycle_video_id": video_id,
                "full_cycle_db": str(path),
                "full_cycle_run_status": str(data.get("_run_status") or ""),
                "full_cycle_profile_json": _short(data.get("_profile_json") or "", 2000),
                "full_cycle_pending_stages": pending_stages,
                "full_cycle_pending_stage_count": len(pending_stages),
                "full_cycle_running_stages": running_stages,
                "full_cycle_running_stage_count": len(running_stages),
                "full_cycle_stage_updated_at": str(data.get("updated_at") or ""),
                "full_cycle_stage_started_at": str(data.get("started_at") or ""),
                "full_cycle_stage_age_hours": round(stage_age_hours, 3),
                "source_authority": "authoritative_full_cycle",
                "executor_binding_hint": "fullcycle_autoresume_wake_bridge",
                "priority_factors": factors,
                "state_explanation": STATE_EXPLANATIONS.get(state, ""),
                "what": descriptions["what"],
                "why": descriptions["why"],
                "consequence": descriptions["consequence"],
                "external_dependency": external,
                "source_age_hours": round(stage_age_hours, 2),
                "source_file_age_hours": round(_age_hours(path), 2),
                "sqlite_wal_safe_authority": True,
            },
        ))
        retired = self.store.reconcile_source(str(path), {work_id}, reason="fullcycle_active_stage_authority")
        self.scan_stats["source_items_retired"] += retired
        return 1

    def _mark_stale_running(self) -> None:
        now = time.time()
        for item in self.store.list_open(5000):
            if item.get("state") != "running":
                continue
            meta = item.get("metadata") or {}
            # A1.13.12.5: FullCycle running state is persisted in its authoritative
            # stage row.  Generic source-file mtime cannot invalidate it because
            # SQLite WAL can leave the main database file mtime unchanged.  The
            # dedicated FullCycle/runtime recovery path owns interruption recovery.
            if str(meta.get("source_authority") or "") == "authoritative_full_cycle":
                self.scan_stats["fullcycle_running_generic_stale_exempted"] += 1
                continue
            age_hours = float(meta.get("source_age_hours") or 0.0)
            if age_hours >= 2.0:
                try:
                    self.store.set_state(str(item["work_id"]), "stalled", details={"reason": "running_without_recent_source_update", "age_hours": age_hours})
                except Exception:
                    pass

    def _write_snapshot(self, summary: dict[str, Any]) -> None:
        out_dir = self.root / "data" / "project_state"
        out_dir.mkdir(parents=True, exist_ok=True)
        open_items = self.store.list_open(400)
        compact = []
        for item in open_items:
            meta = item.get("metadata") or {}
            compact.append({
                "work_id": item.get("work_id"), "summary": item.get("summary"), "domain": item.get("domain"),
                "project_id": item.get("project_id"), "stage": item.get("stage"), "state": item.get("state"),
                "priority": item.get("priority"), "error_hash": item.get("error_hash"),
                "why": meta.get("why"), "next_action": meta.get("ai_next_action") or meta.get("next_action") or "",
            })
        current = {
            "version": VERSION, "generated_at": _utc_now(), "summary": summary,
            "focus": self.focus, "top_open_work": compact[:80],
        }
        from novelfinder.services.safe_io import atomic_write_text
        atomic_write_text(out_dir / "CURRENT_STATE.json", json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
        issues = [x for x in compact if x.get("state") in {"failed", "stalled", "blocked", "wait_external", "review"}]
        from novelfinder.services.safe_io import atomic_write_text
        atomic_write_text(out_dir / "OPEN_ISSUES.json", json.dumps({"generated_at": _utc_now(), "items": issues[:200]}, ensure_ascii=False, indent=2), encoding="utf-8")


def discover(root: Path | str, store: CompletionStore) -> dict[str, Any]:
    return CompletionDiscovery(root, store).scan()

