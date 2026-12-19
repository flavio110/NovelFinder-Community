from __future__ import annotations

import importlib
import importlib.util
import sys
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value

import hashlib
import json
from pathlib import Path
from typing import Any

from .adaptive_resource_broker_a113 import AdaptiveResourceBroker
from .completion_focus_a113 import load_focus, resource_policy
from .completion_store_a113 import CompletionStore, WorkItem
# A1.13.13A.10.9.15.5 PTH_BOOTSTRAP_QUARANTINE_HOTFIX
def _load_known_launcher_spec_a109155():
    """Resolve the native binding and survive a transient sys.modules eviction.

    The normal import remains authoritative.  The private file-loader is used
    only for the exact KeyError emitted by importlib when the canonical module
    disappears from sys.modules while it is being finalized.
    """
    module_name = (__package__ or "novelfinder.services") + ".completion_native_binding_a113"
    last_key_error = None
    for _attempt in range(2):
        try:
            _module = importlib.import_module(module_name)
            _known = getattr(_module, "known_launcher_spec", None)
            if not callable(_known):
                raise ImportError("KNOWN_LAUNCHER_SPEC_NOT_CALLABLE:" + module_name)
            return _known
        except KeyError as _exc:
            if not _exc.args or str(_exc.args[0]) != module_name:
                raise
            last_key_error = _exc
            sys.modules.pop(module_name, None)
            importlib.invalidate_caches()

    _source = Path(__file__).with_name("completion_native_binding_a113.py")
    if not _source.is_file():
        raise ModuleNotFoundError(str(_source)) from last_key_error
    _alias = (__package__ or "novelfinder.services") + "._completion_native_binding_a109155"
    _spec = importlib.util.spec_from_file_location(_alias, _source)
    if _spec is None or _spec.loader is None:
        raise ImportError("NATIVE_BINDING_SPEC_UNAVAILABLE:" + str(_source)) from last_key_error
    _module = importlib.util.module_from_spec(_spec)
    sys.modules[_alias] = _module
    try:
        _spec.loader.exec_module(_module)
    except Exception:
        sys.modules.pop(_alias, None)
        raise
    _known = getattr(_module, "known_launcher_spec", None)
    if not callable(_known):
        sys.modules.pop(_alias, None)
        raise ImportError("KNOWN_LAUNCHER_SPEC_NOT_CALLABLE:" + _alias)
    return _known


known_launcher_spec = _load_known_launcher_spec_a109155()

VERSION = "A1.13.7-completion-planner-fast-reuse-progressive-council-1"

SYSTEM_PROMPT = """You are the NovelFinder Autonomous Completion Supervisor.
Your job is to finish unfinished NovelFinder work with minimal repeated effort.
Use concise engineering judgment, not chain-of-thought. Return only a JSON object.
Do not include secrets. Do not recommend bypassing CAPTCHA, authentication, DRM, access controls, or provider limits.
Prefer verified reuse/resume over redoing expensive work. If the blocker is external, say so.
When code changes are needed, identify only the smallest likely target files and an explicit validation plan.
Schema:
{
  "diagnosis": "short",
  "importance_explanation": "short",
  "risk_if_ignored": "short",
  "next_action": "specific",
  "action_kind": "inspect|verify|resume|retry|research|code_fix|wait_external|close",
  "target_files": ["relative/path.py"],
  "validation": ["specific checks"],
  "resource_role": "reasoning|code|tools|math|physics|general",
  "use_external": true,
  "paid_worth_it": true,
  "expected_gain": 0.0,
  "confidence": 0.0
}
"""


def _clip(value: Any, n: int = 3000) -> str:
    text = str(value or "")
    return text[:n]


def _update_item(store: CompletionStore, item: dict[str, Any], metadata: dict[str, Any]) -> dict[str, Any]:
    return store.upsert(WorkItem(
        work_id=str(item.get("work_id") or ""),
        domain=str(item.get("domain") or "project"),
        project_id=str(item.get("project_id") or ""),
        stage=str(item.get("stage") or ""),
        state=str(item.get("state") or "discovered"),
        priority=float(item.get("priority") or 0.0),
        source=str(item.get("source") or ""),
        summary=str(item.get("summary") or ""),
        error_hash=str(item.get("error_hash") or ""),
        error_text=str(item.get("error_text") or ""),
        attempts=int(item.get("attempts") or 0),
        external_dependency=bool(item.get("external_dependency")),
        estimated_cost_usd=float(item.get("estimated_cost_usd") or 0.0),
        input_fingerprint=str(item.get("input_fingerprint") or ""),
        metadata=metadata,
    ))


class CompletionPlanner:
    def __init__(self, root: Path | str, store: CompletionStore) -> None:
        self.root = Path(root)
        self.store = store

    def analyze(self, work_id: str) -> dict[str, Any]:
        item = self.store.get(work_id)
        if not item:
            return {"status": "NOT_FOUND", "work_id": work_id}
        focus = load_focus(self.root)
        policy = policy_dynamic_value('dyn_bca23b464be773275c64eb80', resource_policy(focus, work_id))
        metadata = dict(item.get("metadata") or {})

        # Deterministic fast paths avoid spending 1-2 minutes of LLM latency on
        # states whose next action is already proven by authoritative evidence.
        fast = self._authoritative_fast_path(item, metadata, policy, self.root)
        if fast is not None:
            answer = self._sanitize(fast)
            ai_meta = {
                "status": "DETERMINISTIC_FAST_PATH",
                "provider_id": "a113_deterministic",
                "model": "state-machine",
                "paid": False,
                "estimated_cost_usd": 0.0,
                "actual_cost_usd": 0.0,
                "latency_ms": 0.0,
                "raw_response_persisted": False,
                "reason": "authoritative_state_already_determines_action",
            }
            return self._persist_plan(work_id, item, metadata, answer, ai_meta, policy)

        recovered = self._recover_pending_handoff(item, metadata)
        if recovered is not None:
            answer = self._sanitize(recovered)
            ai_meta = {
                "status": "DETERMINISTIC_REUSE",
                "provider_id": "a113_handoff_recovery",
                "model": "durable-dispatch",
                "paid": False,
                "estimated_cost_usd": 0.0,
                "actual_cost_usd": 0.0,
                "latency_ms": 0.0,
                "raw_response_persisted": False,
                "reason": "pending_handoff_newer_than_unchanged_source",
            }
            return self._persist_plan(work_id, item, metadata, answer, ai_meta, policy)

        broker_settings = {
            "allow_paid_external": bool(policy["allow_paid_external"]),
            "automatic_paid": bool(policy["automatic_paid"]),
            "max_cost_per_task_usd": float(policy["max_cost_per_task_usd"]),
            "max_cost_per_hour_usd": float(policy["max_cost_per_hour_usd"]),
            "max_cost_per_day_usd": float(policy["max_cost_per_day_usd"]),
            "max_identical_paid_retry": int(policy["max_identical_paid_retry"]),
            "local_first_when_efficient": not bool(policy.get("prefer_external_when_faster")),
            "existing_paid_capacity_first": True,
            "cognitive_council_enabled": True,
            "cognitive_council_max_members": min(3, max(1, int(policy.get("planner_rounds") or 1))),
            "cognitive_council_force_hermes": True,
            "autostart_hermes": True,
            "council_remote_timeout_seconds": 35.0,
            "council_local_timeout_seconds": 75.0,
            "council_max_output_tokens": 520,
            "cognitive_council_early_consensus_ratio": 0.70,
        }
        broker = AdaptiveResourceBroker(self.root, self.store, broker_settings)
        context = {
            "work_id": item.get("work_id"),
            "summary": item.get("summary"),
            "domain": item.get("domain"),
            "project_id": item.get("project_id"),
            "stage": item.get("stage"),
            "state": item.get("state"),
            "priority": item.get("priority"),
            "attempts": item.get("attempts"),
            "error_hash": item.get("error_hash"),
            "error": _clip(item.get("error_text"), 1800),
            "source": item.get("source"),
            "what": metadata.get("what"),
            "why": metadata.get("why"),
            "consequence": metadata.get("consequence"),
            "state_explanation": metadata.get("state_explanation"),
            "priority_factors": metadata.get("priority_factors"),
            "focus_policy": policy,
            "source_excerpt": metadata.get("raw_excerpt"),
        }
        prompt = "Analyze this unfinished NovelFinder work item and choose the next useful action:\n" + json.dumps(context, ensure_ascii=False, indent=2, default=str)
        role = "code" if str(item.get("domain")) == "code" else "reasoning"
        if role == "reasoning" and self._needs_council(item, metadata):
            answer, ai_meta = broker.ask_json_council(
                work_id,
                system=SYSTEM_PROMPT,
                user=prompt,
                role=role,
                task_priority=float(item.get("priority") or 50.0),
                max_members=min(3, max(1, int(policy.get("planner_rounds") or 1))),
            )
        else:
            answer, ai_meta = broker.ask_json(
                work_id,
                system=SYSTEM_PROMPT,
                user=prompt,
                role=role,
                task_priority=float(item.get("priority") or 50.0),
            )
        if not answer:
            fallback = policy_dynamic_value('dyn_a4ec94a8aa1fce273b2787d5', self._deterministic_fallback(item, metadata))
            answer = fallback
            ai_meta = {**ai_meta, "fallback": True}
        answer = self._sanitize(answer)
        return self._persist_plan(work_id, item, metadata, answer, ai_meta, policy)


    def _recover_pending_handoff(self, item: dict[str, Any], metadata: dict[str, Any]) -> dict[str, Any] | None:
        work_id = str(item.get("work_id") or "")
        source_text = str(item.get("source") or "")
        if not work_id or not source_text:
            return None
        handoff = self.root / "data" / "work_control" / "a113_dispatch_inbox" / f"{work_id}.json"
        source = Path(source_text)
        try:
            if not handoff.is_file() or not source.is_file():
                return None
            payload = json.loads(handoff.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                return None
            if str(payload.get("work_id") or "") != work_id:
                return None
            payload_source = str(payload.get("source") or "").replace("\\", "/").casefold()
            current_source = source_text.replace("\\", "/").casefold()
            if payload_source != current_source:
                return None
            # The source has not changed since this dispatch was produced. Reuse
            # the durable plan instead of paying another 1-3 model calls after
            # an index rebuild/restart.
            if handoff.stat().st_mtime + 1.0 < source.stat().st_mtime:
                return None
        except Exception:
            return None
        action = str(payload.get("requested_action") or "").strip().casefold()
        if action not in {"inspect", "verify", "resume", "retry", "research", "code_fix", "wait_external", "close"}:
            return None
        next_action = str(payload.get("next_action") or "").strip()
        if not next_action:
            return None
        return {
            "diagnosis": "Existe um handoff durável ainda válido e a fonte não mudou desde que ele foi criado.",
            "importance_explanation": metadata.get("why") or "Reutilizar análise válida evita repetir inferência sem nova evidência.",
            "risk_if_ignored": metadata.get("consequence") or "O mesmo item pode consumir repetidamente ciclos de IA sem produzir informação nova.",
            "next_action": next_action,
            "action_kind": action,
            "target_files": list(payload.get("target_files") or []),
            "validation": list(payload.get("validation") or []),
            "resource_role": str((payload.get("resource_policy") or {}).get("resource_role") or "reasoning"),
            "use_external": False,
            "paid_worth_it": False,
            "expected_gain": 0.85,
            "confidence": 0.92,
        }

    @staticmethod
    def _needs_council(item: dict[str, Any], metadata: dict[str, Any]) -> bool:
        state = str(item.get("state") or "").casefold()
        domain = str(item.get("domain") or "").casefold()
        priority = float(item.get("priority") or 0.0)
        error_signal = bool(str(item.get("error_hash") or "") or str(item.get("error_text") or ""))
        if state in {"failed", "stalled", "blocked"} and (error_signal or priority >= 80.0):
            return True
        if domain in {"cognitive", "research"} and state in {"failed", "stalled", "review"}:
            return True
        return False

    def _persist_plan(
        self,
        work_id: str,
        item: dict[str, Any],
        metadata: dict[str, Any],
        answer: dict[str, Any],
        ai_meta: dict[str, Any],
        policy: dict[str, Any],
    ) -> dict[str, Any]:
        role = "code" if str(item.get("domain")) == "code" else "reasoning"
        plan_fingerprint = hashlib.sha256((str(item.get("input_fingerprint") or "") + "|" + str(item.get("error_hash") or "") + "|" + str(item.get("state") or "")).encode("utf-8", "replace")).hexdigest()
        metadata.update({
            "ai_plan_fingerprint": plan_fingerprint,
            "ai_diagnosis": answer.get("diagnosis", ""),
            "ai_importance_explanation": answer.get("importance_explanation", ""),
            "ai_risk_if_ignored": answer.get("risk_if_ignored", ""),
            "ai_next_action": answer.get("next_action", ""),
            "ai_action_kind": answer.get("action_kind", "inspect"),
            "ai_target_files": answer.get("target_files", []),
            "ai_validation": answer.get("validation", []),
            "ai_resource_role": answer.get("resource_role", role),
            "ai_use_external": bool(answer.get("use_external", False)),
            "ai_paid_worth_it": bool(answer.get("paid_worth_it", False)),
            "ai_expected_gain": float(answer.get("expected_gain") or 0.0),
            "ai_confidence": float(answer.get("confidence") or 0.0),
            "ai_provider": ai_meta,
            "resource_policy": policy,
            "raw_ai_response_persisted": False,
        })
        # Newly discovered evidence must not remain invisible forever. Planning
        # classifies it into a concrete lane, but never marks it done by opinion.
        current_state = str(item.get("state") or "discovered")
        action_kind = str(metadata.get("ai_action_kind") or "inspect")
        classified_state = current_state
        if current_state == "discovered":
            if action_kind == "wait_external":
                classified_state = "wait_external"
            elif action_kind == "verify":
                classified_state = "review"
            elif action_kind == "inspect":
                classified_state = "review"
            elif action_kind in {"resume", "retry", "research", "code_fix"}:
                classified_state = "ready"
            if classified_state != current_state:
                item = dict(item)
                item["state"] = classified_state
                metadata["triage_from_state"] = current_state
                metadata["triage_classified_state"] = classified_state
        _update_item(self.store, item, metadata)
        self.store.emit(work_id, "ai_plan", {
            "action_kind": metadata["ai_action_kind"], "confidence": metadata["ai_confidence"],
            "provider_id": ai_meta.get("provider_id"), "paid": ai_meta.get("paid", False),
            "cost_usd": ai_meta.get("actual_cost_usd", ai_meta.get("estimated_cost_usd", 0.0)),
        })
        return {"status": "PASS", "work_id": work_id, "plan": answer, "provider": ai_meta, "resource_policy": policy}

    @staticmethod
    def _authoritative_fast_path(
        item: dict[str, Any],
        metadata: dict[str, Any],
        policy: dict[str, Any],
        root: Path,
    ) -> dict[str, Any] | None:
        state = str(item.get("state") or "")
        authority = str(metadata.get("source_authority") or "")
        error = str(item.get("error_text") or "").strip()
        launcher = known_launcher_spec(root, item)
        if launcher is not None and state in {"ready", "failed", "stalled", "review", "blocked", "discovered"}:
            action = "retry" if state in {"failed", "stalled"} else "resume"
            return {
                "diagnosis": f"Existe executor oficial já instalado para {launcher['label']}.",
                "importance_explanation": metadata.get("why") or "Usar o executor nativo fecha a lacuna entre detectar a pendência e realmente executá-la.",
                "risk_if_ignored": metadata.get("consequence") or "O item permanecerá em handoff sem consumidor.",
                "next_action": f"Executar {launcher['launcher_name']} e reescanear a fonte após o retorno.",
                "action_kind": action, "target_files": [],
                "validation": ["Conferir retorno do launcher nativo.", "Reescanear a fonte e confirmar mudança de estado/evidência."],
                "resource_role": "tools", "use_external": False, "paid_worth_it": False,
                "expected_gain": 0.9, "confidence": 0.98,
            }
        if state == "wait_external":
            return {
                "diagnosis": "Dependência externa já classificada; repetir agora não cria nova evidência.",
                "importance_explanation": metadata.get("why") or "O item continua relevante, mas precisa da condição externa antes de consumir novo trabalho.",
                "risk_if_ignored": metadata.get("consequence") or "A etapa continuará aguardando a condição externa.",
                "next_action": "Aguardar a condição externa e revalidar quando credencial, quota, serviço ou conta mudar.",
                "action_kind": "wait_external", "target_files": [],
                "validation": ["Confirmar mudança da dependência externa antes de nova tentativa."],
                "resource_role": "reasoning", "use_external": False, "paid_worth_it": False,
                "expected_gain": 0.2, "confidence": 0.98,
            }
        if authority == "authoritative_full_cycle" and state == "ready" and not error:
            return {
                "diagnosis": "FullCycle autoritativo possui etapa pendente pronta para retomada.",
                "importance_explanation": metadata.get("why") or "Retomar pelo checkpoint libera a continuação sem recomputar etapas válidas.",
                "risk_if_ignored": metadata.get("consequence") or "O run continuará pendente mesmo com capacidade de retomada.",
                "next_action": "Emitir wake nativo para o FullCycle create_or_resume existente, preservando checkpoints e identidade do run.",
                "action_kind": "resume", "target_files": [],
                "validation": ["Confirmar consumo do autoresume_wake.json.", "Confirmar mudança real do estado da etapa/run no full_cycle.sqlite."],
                "resource_role": "tools", "use_external": False, "paid_worth_it": False,
                "expected_gain": 0.95, "confidence": 0.99,
            }
        if state in {"review", "verify_only"} and not error:
            return {
                "diagnosis": "Já existe resultado/candidato; o próximo ganho vem de verificação, não de recomputação.",
                "importance_explanation": metadata.get("why") or "Validar o que já existe evita trabalho duplicado.",
                "risk_if_ignored": metadata.get("consequence") or "O candidato pode ficar indefinidamente aberto.",
                "next_action": "Verificar a evidência existente e fechar ou reclassificar com causa concreta.",
                "action_kind": "verify", "target_files": [],
                "validation": ["Reescanear a fonte autoritativa e confirmar estado terminal ou bloqueio específico."],
                "resource_role": "reasoning", "use_external": False, "paid_worth_it": False,
                "expected_gain": 0.7, "confidence": 0.9,
            }
        return None

    @staticmethod
    def _sanitize(answer: dict[str, Any]) -> dict[str, Any]:
        action = str(answer.get("action_kind") or "inspect").strip().casefold()
        if action not in {"inspect", "verify", "resume", "retry", "research", "code_fix", "wait_external", "close"}:
            action = "inspect"
        files = []
        for raw in answer.get("target_files") or []:
            p = str(raw or "").strip().replace("\\", "/")
            if p and not p.startswith("/") and ".." not in Path(p).parts:
                files.append(p[:260])
        def fnum(key: str) -> float:
            try:
                return max(0.0, min(1.0, float(answer.get(key) or 0.0)))
            except Exception:
                return 0.0
        return {
            "diagnosis": _clip(answer.get("diagnosis"), 1200),
            "importance_explanation": _clip(answer.get("importance_explanation"), 1200),
            "risk_if_ignored": _clip(answer.get("risk_if_ignored"), 1200),
            "next_action": _clip(answer.get("next_action"), 1600),
            "action_kind": action,
            "target_files": files[:6],
            "validation": [_clip(x, 500) for x in (answer.get("validation") or [])[:8]],
            "resource_role": str(answer.get("resource_role") or "reasoning")[:40],
            "use_external": bool(answer.get("use_external", False)),
            "paid_worth_it": bool(answer.get("paid_worth_it", False)),
            "expected_gain": fnum("expected_gain"),
            "confidence": fnum("confidence"),
        }

    @staticmethod
    def _deterministic_fallback(item: dict[str, Any], metadata: dict[str, Any]) -> dict[str, Any]:
        state = str(item.get("state") or "")
        error = str(item.get("error_text") or "")
        if state == "wait_external":
            action_kind = "wait_external"
            next_action = "Confirmar a dependência externa (credencial, quota ou serviço) e somente retomar quando ela estiver disponível."
        elif state in {"failed", "stalled"}:
            action_kind = "inspect"
            next_action = "Localizar a primeira causa verificável da falha, comparar com tentativas anteriores e produzir uma hipótese diferente antes de repetir."
        elif state == "review":
            action_kind = "verify"
            next_action = "Validar o candidato/artefato existente e fechar a etapa se a evidência já for suficiente."
        else:
            action_kind = "resume"
            next_action = "Retomar do último ponto verificável sem refazer artefatos válidos."
        return {
            "diagnosis": error[:500] or metadata.get("state_explanation") or "Classificação determinística do estado atual.",
            "importance_explanation": metadata.get("why") or "Fechar este item reduz trabalho aberto e libera dependências.",
            "risk_if_ignored": metadata.get("consequence") or "Pode continuar consumindo fila ou bloquear etapas posteriores.",
            "next_action": next_action,
            "action_kind": action_kind,
            "target_files": [],
            "validation": ["Confirmar mudança real de estado e evidência terminal ou novo bloqueio classificado."],
            "resource_role": "reasoning",
            "use_external": False,
            "paid_worth_it": False,
            "expected_gain": 0.5,
            "confidence": 0.55,
        }


# BEGIN NOVELFINDER A1.13.14.3.3 INTENT ROUTER
try:
    from novelfinder.services.computer_use_intent_router_a1131433 import (
        capability as computer_use_intent_capability_a1131433,
        classify as computer_use_classify_a1131433,
        route_task as computer_use_route_task_a1131433,
    )
    COMPUTER_USE_INTENT_ROUTER_A1131433_AVAILABLE = True
except Exception:
    COMPUTER_USE_INTENT_ROUTER_A1131433_AVAILABLE = False

    def computer_use_classify_a1131433(task, **kwargs):
        return {
            "version": "A1.13.14.3.3",
            "route": "general",
            "needs_computer": False,
            "automatic_paid": False,
        }

    def computer_use_route_task_a1131433(task, **kwargs):
        return computer_use_classify_a1131433(
            task,
            **kwargs,
        )

    def computer_use_intent_capability_a1131433():
        return {
            "capability": "computer_use_intent_router",
            "ready": False,
            "automatic_paid": False,
        }
# END NOVELFINDER A1.13.14.3.3 INTENT ROUTER


# BEGIN NOVELFINDER A1.13.14.3.4 GUARDED EXECUTION LOOP
try:
    from novelfinder.services.computer_use_execution_loop_a1131434 import (
        capability as computer_use_execution_capability_a1131434,
        dry_run as computer_use_dry_run_a1131434,
        execute_plan as computer_use_execute_plan_a1131434,
        snapshot as computer_use_snapshot_a1131434,
    )
    COMPUTER_USE_EXECUTION_LOOP_A1131434_AVAILABLE = True
except Exception:
    COMPUTER_USE_EXECUTION_LOOP_A1131434_AVAILABLE = False

    def computer_use_execution_capability_a1131434():
        return {
            "ready": False,
            "automatic_paid": False,
        }

    def computer_use_dry_run_a1131434(plan):
        return {
            "valid": False,
        }

    def computer_use_execute_plan_a1131434(plan):
        raise RuntimeError(
            "Computer Use execution loop unavailable"
        )

    def computer_use_snapshot_a1131434(**kwargs):
        return {
            "ok": False,
        }
# END NOVELFINDER A1.13.14.3.4 GUARDED EXECUTION LOOP


# BEGIN NOVELFINDER A1.13.14.3.5 LOCAL ACTION PLANNER
try:
    from novelfinder.services.computer_use_local_action_planner_a1131435 import (
        capability as computer_use_local_planner_capability_a1131435,
        plan_task as computer_use_plan_task_a1131435,
        select_model as computer_use_select_model_a1131435,
    )
    COMPUTER_USE_LOCAL_ACTION_PLANNER_A1131435_AVAILABLE = True
except Exception:
    COMPUTER_USE_LOCAL_ACTION_PLANNER_A1131435_AVAILABLE = False

    def computer_use_plan_task_a1131435(task, **kwargs):
        return {
            "version": "A1.13.14.3.5",
            "status": "UNAVAILABLE",
            "task": task,
            "automatic_paid": False,
            "plan": None,
        }

    def computer_use_local_planner_capability_a1131435():
        return {
            "capability": "local_action_planner",
            "ready": False,
            "automatic_paid": False,
        }

    def computer_use_select_model_a1131435(models=None):
        return None
# END NOVELFINDER A1.13.14.3.5 LOCAL ACTION PLANNER


# BEGIN NOVELFINDER A1.13.14.3.6 PLAN EXECUTION POLICY
try:
    from novelfinder.services.computer_use_plan_execution_policy_a1131436 import (
        authorize_plan as computer_use_authorize_plan_a1131436,
        capability as computer_use_execution_policy_capability_a1131436,
        classify_plan as computer_use_classify_plan_a1131436,
        plan_and_execute as computer_use_plan_and_execute_a1131436,
    )
    COMPUTER_USE_EXECUTION_POLICY_A1131436_AVAILABLE = True
except Exception:
    COMPUTER_USE_EXECUTION_POLICY_A1131436_AVAILABLE = False

    def computer_use_execution_policy_capability_a1131436():
        return {
            "ready": False,
            "automatic_paid": False,
        }

    def computer_use_classify_plan_a1131436(plan):
        return {
            "valid": False,
            "automatic_paid": False,
        }

    def computer_use_authorize_plan_a1131436(plan, **kwargs):
        return {
            "status": "UNAVAILABLE",
            "automatic_paid": False,
        }

    def computer_use_plan_and_execute_a1131436(task, **kwargs):
        return {
            "status": "UNAVAILABLE",
            "executed": False,
            "automatic_paid": False,
        }
# END NOVELFINDER A1.13.14.3.6 PLAN EXECUTION POLICY


# BEGIN NOVELFINDER A1.13.14.3.7 CLOSED LOOP AGENT
try:
    from novelfinder.services.computer_use_closed_loop_agent_a1131437 import (
        capability as computer_use_closed_loop_capability_a1131437,
        evaluate_goal as computer_use_evaluate_goal_a1131437,
        run_closed_loop as computer_use_run_closed_loop_a1131437,
    )
    COMPUTER_USE_CLOSED_LOOP_A1131437_AVAILABLE = True
except Exception:
    COMPUTER_USE_CLOSED_LOOP_A1131437_AVAILABLE = False

    def computer_use_closed_loop_capability_a1131437():
        return {
            "ready": False,
            "automatic_paid": False,
        }

    def computer_use_run_closed_loop_a1131437(task, **kwargs):
        return {
            "status": "UNAVAILABLE",
            "task": task,
            "automatic_paid": False,
        }

    def computer_use_evaluate_goal_a1131437(*args, **kwargs):
        return {
            "done": False,
            "confidence": 0.0,
        }
# END NOVELFINDER A1.13.14.3.7 CLOSED LOOP AGENT


# BEGIN NOVELFINDER A1.13.14.3.8 VISUAL GROUNDING
try:
    from novelfinder.services.computer_use_visual_grounding_a1131438 import (
        accessible_controls as computer_use_accessible_controls_a1131438,
        capability as computer_use_visual_grounding_capability_a1131438,
        discover_vision_models as computer_use_discover_vision_models_a1131438,
        ground_accessibility as computer_use_ground_accessibility_a1131438,
        ground_target as computer_use_ground_target_a1131438,
    )
    COMPUTER_USE_VISUAL_GROUNDING_A1131438_AVAILABLE = True
except Exception:
    COMPUTER_USE_VISUAL_GROUNDING_A1131438_AVAILABLE = False

    def computer_use_visual_grounding_capability_a1131438():
        return {
            "ready": False,
            "automatic_click": False,
            "automatic_paid": False,
        }

    def computer_use_discover_vision_models_a1131438():
        return {
            "vision_models": [],
            "selected_vision_model": None,
        }

    def computer_use_ground_accessibility_a1131438(target):
        return {
            "ok": False,
            "target": target,
        }

    def computer_use_ground_target_a1131438(target):
        return {
            "ok": False,
            "target": target,
            "automatic_paid": False,
        }

    def computer_use_accessible_controls_a1131438(**kwargs):
        return {
            "ok": False,
            "items": [],
        }
# END NOVELFINDER A1.13.14.3.8 VISUAL GROUNDING
