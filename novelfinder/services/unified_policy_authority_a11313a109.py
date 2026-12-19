"""Policy lookup at the configuration boundary.

`policy_dynamic_value(id, computed)` returns the live computed value unless a
local override exists for that id (an override of the wrong type is ignored
with a diagnostic, since the computed value is the real one).

`policy_site_value(id, token)` is different: at every one of its call sites
the second argument is an opaque placeholder ("site_2aa16c...") left by an
externalised site-configuration registry that is not part of this
repository. That token is never data. The value comes from, in order:
1. an override in data/policy_overrides.json (validated against the
   registered default's type when there is one; callers without a default can
   pass `expected_type` to keep that validation; non-bool values are refused
   for boolean settings, so the string "False" never counts as a value);
2. _SITE_DEFAULTS, a registry of defaults inferred from how the code uses
   each id; none of them was recovered from the original registry (see
   DEFAULTS_PROVENANCE), and they are to be replaced by the originals;
3. otherwise an UnresolvedPolicy value, which refuses every use (number,
   text, truth value, comparison, collection, attribute) with an
   UnresolvedPolicyError naming the key, where it came from and how it was
   being used. It is never truthy, so an unresolved setting can never grant
   a permission. Nothing is guessed from the token, the variable name or the
   value's clamp range.

policy_diagnostics() reports the unresolved settings actually used, invalid
overrides and the provenance of the registered defaults.
"""
from __future__ import annotations

import copy
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Optional

_OVERRIDES_ENV = "NOVELFINDER_POLICY_OVERRIDES_PATH"

_SITE_DEFAULTS: dict[str, Any] = {
    "legacy.app._automatic_repair_boot.L127": {"ran": False, "reason": "unavailable"},
    "legacy.app._nf_a1131210742_video_id.fallback.L329": "",
    "legacy.app._nf_a1131210742_fullcycle_db.fallback.L345": "",
    "legacy.app._adaptive_item_vram.L928": 24,
    "legacy.app.policy_labels.L1142": {"Automático": "auto", "Leve": "light", "Máximo": "maximum"},
    "legacy.app.policy_names.L1145": {
        "visual_ai": "IA visual (análise de cenas)",
        "ocr": "OCR de legendas embutidas",
        "research": "Pesquisa e verificação de fontes",
        "translation": "Tradução e legendas",
        "dubbing": "Dublagem automática",
    },
    "legacy.app.youtube_privacy_labels.L1373": {"Privado": "private", "Não listado": "unlisted", "Público": "public"},
    "legacy.app.youtube_publication_modes.L1374": {
        "Um v\u00eddeo + t\u00edtulos/legendas; dublagens PT/EN via YouTube Studio": "multilanguage",
        "Separado — português e inglês": "separate2",
        "Separado — português, inglês e chinês": "separate3",
    },
    "legacy.app.stored_youtube_privacy.L1377": "private",
    "legacy.app._nf_a113121073_resource_block.L1670": False,
    "legacy.app.research_turbo_report.L2025": {},
    "legacy.app.visual_ai_policy.L2237": "light",
    "legacy.app.visual_ai_policy.L2239": "maximum",
    "legacy.app.automatic_dubbing_claimed.L2876": False,
    "legacy.app.automatic_dubbing_claimed.L2878": True,
    "legacy.app.allow_partial_dub.L2917": True,
    "legacy.app.repair_research_context.L2928": {},
    "legacy.app.allow_partial_dub.L2963": True,
    "legacy.app.automatic_dubbing_claimed.L3058": False,
    "legacy.app.youtube_privacy.L3839": "private",
    "legacy.app.scheduled_publish_at.L3842": None,
    "legacy.app.youtube_privacy.L3844": "private",
    "legacy.app.youtube_privacy.L3846": "private",
    "legacy.app.youtube_privacy.L3865": "public",
    "legacy.app.youtube_privacy.L3871": "private",
    "legacy.app.youtube_privacy.L3877": "private",
    "legacy.app.publish_results.L3908": [],
    "legacy.novelfinder.services.consistency_fabric._CONTENTION_EWMA.L70": {},
    "legacy.novelfinder.services.consistency_fabric.named_file_lock.timeout.L36": 10.0,
    "legacy.novelfinder.services.consistency_fabric.atomic_json_write.timeout.L39": 10.0,
    "legacy.novelfinder.services.consistency_fabric.adaptive_delay.cap.L91": 2.0,
    "legacy.novelfinder.services.consistency_fabric.sqlite_transaction.timeout.L145": 12.0,
    "legacy.novelfinder.services.consistency_fabric.connect_sqlite_resilient.timeout.L756": 12.0,
    "legacy.novelfinder.services.consistency_fabric._nf_group_tx_replace_with_retry.timeout.L906": 8.0,
    "legacy.novelfinder.services.consistency_fabric.publish_artifact_group_transaction.lock_timeout.L1139": 30.0,
    "legacy.novelfinder.services.consistency_fabric.non_marker_published.L1248": 0,
    "legacy.novelfinder.services.consistency_fabric.non_marker_published.L1258": 1,
    "legacy.novelfinder.services.consistency_fabric.recover_artifact_group_transaction.lock_timeout.L1292": 30.0,
    "legacy.novelfinder.utils.escaped.L102": False,
    "legacy.novelfinder.utils.escaped.L107": False,
    "legacy.novelfinder.utils.escaped.L109": True,
    "legacy.novelfinder.utils.escaped.L138": False,
    "legacy.novelfinder.utils.escaped.L144": False,
    "legacy.novelfinder.utils.escaped.L148": True,
    "legacy.novelfinder.services.search.web_search.timeout.L689": 20,
    "legacy.novelfinder.services.search.web_search.workers.L691": 4,
    "legacy.novelfinder.services.web_pages.fetch_research_pages.workers.L715": 4,
    "legacy.novelfinder.services.web_pages.crawl_budget.L779": 0,
    "legacy.novelfinder.services.frames.extract_frames.max_frames.L101": 50,
    "legacy.novelfinder.services.ocr._reader.prefer_gpu.L19": True,
    "legacy.novelfinder.services.ocr.use_gpu.L26": False,
    "legacy.novelfinder.services.ocr.use_gpu.L32": False,
    "legacy.novelfinder.services.ocr.paddle_enabled.L197": False,
    "legacy.novelfinder.candidate_verifier.limits.L175": {
        "characters": 40, "locations": 30, "organizations": 25,
        "phrases": 40, "items": 30, "chronology": 20,
    },
    "legacy.novelfinder.services.reading_sources.content_verified.L2328": True,
    "legacy.novelfinder.services.research_brain.RESEARCH_BRAIN_VERSION.L12": "1.0.2-dev",
    "legacy.novelfinder.services.autonomous_research.AUTONOMOUS_RESEARCH_VERSION.L18": "1.0.2-dev",
    "legacy.novelfinder.services.network_download_resilience_v2.backoff_seconds.cap.L24": 60.0,
    "legacy.novelfinder.chunk_parser._list.limit.L46": 12,
    "legacy.novelfinder.services.universal_cross_system_active_controller_a112042.MAX_LIMIT.L22": 4,
    "legacy.novelfinder.services.universal_cross_system_active_controller_a112042.MIN_LIMIT.L23": 1,
    "legacy.novelfinder.services.universal_cross_system_active_controller_a112042.cap.L215": 1e6,
    "legacy.novelfinder.services.atomic_state_io.named_file_lock.timeout.L44": 10.0,
    "legacy.novelfinder.services.atomic_state_io.atomic_json_write.timeout.L162": 10.0,
    "legacy.novelfinder.services.atomic_state_io.concurrency_selftest.workers.L222": 8,
    "legacy.novelfinder.services.atomic_state_io.concurrency_selftest.writes_per_worker.L222": 25,
    # A new value on purpose: the unregistered placeholder made every provider
    # dispatch fall through to `values = []`, which _cached_provider_call then
    # wrote to the week-long search cache. Bumping the key orphans those entries.
    "legacy.novelfinder.services.search_providers.SEARCH_PROVIDER_CACHE_VERSION.L31": "search-providers-1.0.2-dev",
    "legacy.novelfinder.services.search_providers.search_searxng.timeout.L86": 20,
    "legacy.novelfinder.services.search_providers.search_brave.timeout.L146": 20,
    "legacy.novelfinder.services.search_providers.search_ddgs.timeout.L175": 20,
    "legacy.novelfinder.services.search_providers.search_duckduckgo_tor.timeout.L246": 45,
    "legacy.novelfinder.services.search_providers.search_tavily.timeout.L328": 20,
    "legacy.novelfinder.services.search_providers.search_exa.timeout.L386": 20,
    "legacy.novelfinder.services.search_providers.search_jina.timeout.L450": 20,
    "legacy.novelfinder.services.search_providers.provider_rank.L514": 100,
    "legacy.novelfinder.services.search_providers.provider.L611": "searxng",
    "legacy.novelfinder.services.search_providers.provider.L612": "duckduckgo_tor",
    "legacy.novelfinder.services.search_providers.provider.L613": "onion_index",
    "legacy.novelfinder.services.search_providers.provider.L627": "searxng",
    "legacy.novelfinder.services.search_providers.provider.L634": "brave",
    "legacy.novelfinder.services.search_providers.provider.L641": "tavily",
    "legacy.novelfinder.services.search_providers.provider.L648": "jina",
    "legacy.novelfinder.services.search_providers.provider.L655": "exa",
    "legacy.novelfinder.services.search_providers.provider.L662": "duckduckgo_tor",
    "legacy.novelfinder.services.search_providers.provider.L669": "ahmia",
    "legacy.novelfinder.services.search_providers.provider.L681": "onion_index",
    "legacy.novelfinder.services.search_providers.provider.L687": "ddgs",
    "legacy.novelfinder.services.search_providers.active_providers.L725": 2,
    "legacy.novelfinder.services.search_providers.active_providers.L728": 1,
    "legacy.novelfinder.services.search_providers.productive_providers.L737": 2,
    "legacy.novelfinder.services.search_providers.multi_provider_search.timeout.L761": 20,
    "legacy.novelfinder.services.search_providers.multi_provider_search.workers.L763": 4,
    "legacy.novelfinder.services.search_providers.active_providers.L771": [],
    "legacy.novelfinder.services.onion_research.extract_onion_urls.limit.L91": 50,
    "legacy.novelfinder.services.onion_research.search_ahmia.timeout.L126": 20,
    "legacy.novelfinder.services.onion_research.search.limit.L302": 10,
    # The keys adaptive_research_stopping_policy_a1101.evidence_summary and
    # resource_summary read; the runtime copies only these out of research
    # packets and telemetry so nothing else (raw text, URLs) reaches the policy.
    "legacy.novelfinder.services.adaptive_research_stopping_runtime_a11021._ALLOWED_EVIDENCE_KEYS.L13": (
        "assessment", "recommended_action", "confidence", "conflict_count",
        "missing_evidence_count", "next_query_count", "score_gain", "evidence_gain_class",
        "quality_sufficient_after", "deterministic_can_continue",
    ),
    "legacy.novelfinder.services.adaptive_research_stopping_runtime_a11021._ALLOWED_RESOURCE_KEYS.L18": (
        "provider", "provider_id", "local", "credential_ready", "blocked", "revoked",
        "rate_limited", "quota_exhausted", "retry_after_seconds", "qualified_zero_cost",
        "verified_free", "metered", "estimated_cost", "quota_limit", "quota_remaining",
        "reset_period_seconds",
    ),
    "legacy.novelfinder.services.adaptive_research_stopping_policy_a1101.retry.L100": 0.0,
    "legacy.novelfinder.services.adaptive_research_stopping_policy_a1101.remote_auto_healthy.L113": [],
    "legacy.novelfinder.services.adaptive_research_stopping_policy_a1101.paid_or_unknown_cost_blocked.L115": [],
    "legacy.novelfinder.services.adaptive_research_stopping_policy_a1101.limit_value.L139": 0.0,
    "legacy.novelfinder.services.adaptive_research_stopping_policy_a1101.paid.L258": {
        "provider": "metered_remote", "local": False, "credential_ready": True,
        "qualified_zero_cost": False, "verified_free": False, "metered": True, "estimated_cost": 0.002,
    },
    "legacy.novelfinder.services.adaptive_research_stopping_policy_a1101.paid_result.L260": False,
    "legacy.novelfinder.services.adaptive_research_stopping_policy_a1101.paid_result.L261": "LOCAL_ONLY",
    "legacy.novelfinder.services.completion_store_a113.list_open.limit.L287": 100,
    "legacy.novelfinder.services.completion_store_a113.next_actionable.cooldown_seconds.L441": 300.0,
    "legacy.novelfinder.services.research_network_gateway_a113.fetch_public.timeout.L20": 20,
    # The endpoint URL and the price of the Runpod Chatterbox Turbo route were
    # never recorded in this repo; with these empty the route reports itself
    # unconfigured (see _runpod_chatterbox_configured) until both are set as
    # overrides in data/policy_overrides.json.
    "legacy.novelfinder.services.whole_pipeline_resource_orchestrator_a11310.RUNPOD_CHATTERBOX_ENDPOINT.L26": "",
    "legacy.novelfinder.services.whole_pipeline_resource_orchestrator_a11310.RUNPOD_CHATTERBOX_USD_PER_AUDIO_SECOND.L27": 0.0,
    # Starting values of pressure_snapshot: 0 reads as "not measured" in
    # classify_pressure (RAM only counts when > 0), so a machine without psutil
    # or nvidia-smi is not throttled.
    "legacy.novelfinder.services.whole_pipeline_resource_orchestrator_a11310.cpu.L189": 0.0,
    "legacy.novelfinder.services.whole_pipeline_resource_orchestrator_a11310.ram_total_gb.L190": 0.0,
    "legacy.novelfinder.services.whole_pipeline_resource_orchestrator_a11310.ram_free_gb.L191": 0.0,
    "legacy.novelfinder.services.whole_pipeline_resource_orchestrator_a11310.gpu_util.L192": 0.0,
    "legacy.novelfinder.services.whole_pipeline_resource_orchestrator_a11310.vram_used_pct.L193": 0.0,
    "legacy.novelfinder.services.whole_pipeline_resource_orchestrator_a11310.gpu_temp.L194": 0.0,
    # Extra sentence of the translation system prompt: none by default; with
    # "Projeto pode conter conteúdo adulto legal" + "Preservar linguagem adulta
    # sem censurar ou suavizar" (sovereign policy) it states exactly that.
    "legacy.novelfinder.services.translation.adult_instruction.L361": "",
    "legacy.novelfinder.services.translation.adult_instruction.L366": (
        " O projeto contém conteúdo adulto legal e consensual entre adultos: traduza a linguagem adulta "
        "com fidelidade, sem censurar, suavizar ou acrescentar avisos."
    ),
    # Loop detection in translated subtitles (dominant n-gram count / n-grams).
    # Measured: natural PT/EN lines of 22–26 tokens peak at bigram 0.14 and
    # trigram 0.05 (emphatic "Mais rápido! Mais rápido!"); decoder loops start
    # at bigram 0.22 / trigram 0.24. L425 only applies to outputs already 4.5x
    # longer than the source, hence the lower bar there.
    "legacy.novelfinder.services.subtitle_quality.bigram_ratio.L382": 0.20,
    "legacy.novelfinder.services.subtitle_quality.trigram_ratio.L383": 0.20,
    "legacy.novelfinder.services.subtitle_quality.bigram_ratio.L405": 0.20,
    "legacy.novelfinder.services.subtitle_quality.bigram_ratio.L425": 0.10,
    "legacy.novelfinder.services.unified_observability.enabled.L14": True,
    "legacy.novelfinder.services.unified_observability.read_events.limit.L89": 5000,
    "legacy.novelfinder.services.safe_io_policy.sqlite_connection.timeout.L18": 30.0,  # = its busy_timeout
    "legacy.novelfinder.services.voice_studio.route_neural_dubbing_engines.gpu_free_mb.L90": 0,
    "legacy.novelfinder.services.translation_dubbing_engine_v2.retry.L26": [],
    "legacy.novelfinder.services.translation_dubbing_engine_v2.retry.L82": [],
    # resource_budget_manager mirrors system_safety_supervisor (its state source)
    # and runtime_resource_governor; VRAM floor sized for the 4 GB GTX 1650.
    "legacy.novelfinder.services.resource_budget_manager.enabled.L14": True,
    "legacy.novelfinder.services.resource_budget_manager.reserve_cpu_percent.L15": 25,
    "legacy.novelfinder.services.resource_budget_manager.normal_cpu_workers.L16": 2,
    "legacy.novelfinder.services.resource_budget_manager.pressure_cpu_workers.L17": 1,
    "legacy.novelfinder.services.resource_budget_manager.normal_network_workers.L18": 4,
    "legacy.novelfinder.services.resource_budget_manager.pressure_network_workers.L19": 2,
    "legacy.novelfinder.services.resource_budget_manager.gpu_workers.L20": 1,
    "legacy.novelfinder.services.resource_budget_manager.ffmpeg_workers.L21": 1,
    "legacy.novelfinder.services.resource_budget_manager.reserve_ram_mb.L22": 2048,
    "legacy.novelfinder.services.resource_budget_manager.emergency_ram_mb.L23": 512,
    "legacy.novelfinder.services.resource_budget_manager.reserve_vram_mb.L24": 1024,
    "legacy.novelfinder.services.resource_budget_manager.gpu_soft_c.L25": 75,
    "legacy.novelfinder.services.resource_budget_manager.gpu_hard_c.L26": 85,
    "legacy.novelfinder.services.resource_budget_manager.allowed.L93": True,
    "legacy.novelfinder.services.resource_budget_manager.allowed.L101": False,
    "legacy.novelfinder.services.resource_budget_manager.allowed.L103": False,
    "legacy.novelfinder.services.resource_budget_manager.allowed.L113": False,
    "legacy.novelfinder.services.resource_budget_manager.allowed.L115": False,
    "legacy.novelfinder.services.resource_budget_manager.allowed.L117": False,
    "legacy.novelfinder.services.resource_budget_manager.allowed.L133": False,
    "legacy.novelfinder.services.resource_budget_manager.workers.L111": 1,
    "legacy.novelfinder.services.resource_budget_manager.workers.L119": 1,
    "legacy.novelfinder.services.resource_budget_manager.workers.L124": 1,
    "legacy.novelfinder.services.resource_budget_manager.workers.L129": 1,
    # Codex Solo's autonomous rack may only ever propose a fix to the one real
    # Python package (app.py is special-cased on the line above); every other
    # top-level path (tests/, data/, backups/, venv/, ...) is excluded by
    # blocked_prefixes just below this in the same function.
    # completion_priority_rack_a113.allowed_prefixes (L170) is deliberately NOT registered: it is the
    # scope of code the autonomous executor may modify, a permission that must come from the original
    # registry; unresolved, classify_lane fails closed.
    # A cost limit of 0 means "no limit of this kind".
    "legacy.novelfinder.services.whole_pipeline_resource_orchestrator_a11310.task_limit.L338": 0.0,
    "legacy.novelfinder.services.whole_pipeline_resource_orchestrator_a11310.hour_limit.L342": 0.0,
    "legacy.novelfinder.services.whole_pipeline_resource_orchestrator_a11310.day_limit.L344": 0.0,
}


# Every registered default was inferred during the 2026-09-25 port from how
# the code uses each id; none came from the original registry.
DEFAULTS_PROVENANCE = {
    "source": "agent_inferred",
    "detail": "Inferido pelo agente (porta 1.0.2-dev, 2026-09-25) a partir do uso de cada id no código; "
              "não recuperado do registro original de políticas. Substituir pelos valores originais quando disponíveis.",
}
_MISSING = object()
_state_lock = threading.Lock()
_cache: Optional[dict[str, Any]] = None
_cache_signature: Optional[tuple[str, Optional[int], Optional[int]]] = None
_override_problems: list[dict[str, Any]] = []
_unresolved_uses: dict[str, dict[str, Any]] = {}


class UnresolvedPolicyError(LookupError):
    """A setting whose value is not known was used as if it were."""

    def __init__(self, policy_id: str, token: str, operation: str) -> None:
        self.policy_id, self.token, self.operation = policy_id, token, operation
        super().__init__(
            f"Configuração de política não resolvida: {policy_id!r} ({_origin(policy_id)}), marcador {token!r}; "
            f"tentativa de uso como {operation}. O valor original não está registrado nesta instalação e "
            "nenhum valor foi presumido: restaure-o no registro de políticas (data/policy_overrides.json) "
            "ou no código de origem."
        )


def _origin(policy_id: str) -> str:
    """"novelfinder/services/x.py · nome · linha original N" from an id such
    as legacy.novelfinder.services.x.nome.L84."""
    parts = str(policy_id).split(".")
    if parts and parts[0] == "legacy":
        parts = parts[1:]
    line = parts[-1][1:] if parts and parts[-1][:1] == "L" and parts[-1][1:].isdigit() else ""
    body = parts[:-1] if line else parts
    for split in range(len(body), 0, -1):
        candidate = Path(__file__).resolve().parents[2].joinpath(*body[:split]).with_suffix(".py")
        if candidate.is_file():
            where = "/".join(body[:split]) + ".py"
            name = ".".join(body[split:]) or "?"
            return f"{where} · {name}" + (f" · linha original {line}" if line else "")
    return ".".join(body) + (f" · linha original {line}" if line else "")


def _record_unresolved(policy_id: str, token: str, operation: Optional[str] = None) -> None:
    with _state_lock:
        entry = _unresolved_uses.setdefault(policy_id, {"token": token, "origin": _origin(policy_id), "requested": 0, "operations": []})
        if operation is None:
            entry["requested"] += 1
        elif operation not in entry["operations"]:
            entry["operations"].append(operation)


class UnresolvedPolicy:
    """Stands in for a setting whose value is unknown. Every use raises an
    UnresolvedPolicyError that names the setting; repr() stays safe so the
    value can still be logged or shown in a debugger."""

    __slots__ = ("policy_id", "token")

    def __init__(self, policy_id: str, token: str) -> None:
        self.policy_id, self.token = policy_id, token

    def _refuse(self, operation: str):
        _record_unresolved(self.policy_id, self.token, operation)
        raise UnresolvedPolicyError(self.policy_id, self.token, operation)

    def __repr__(self) -> str:
        return f"<política não resolvida {self.policy_id}>"

    def __bool__(self): self._refuse("valor lógico (condição ou permissão)")
    def __int__(self): self._refuse("número inteiro")
    def __index__(self): self._refuse("número inteiro (índice)")
    def __float__(self): self._refuse("número decimal")
    def __complex__(self): self._refuse("número")
    def __round__(self, *args): self._refuse("número (arredondamento)")
    def __str__(self): self._refuse("texto")
    def __format__(self, spec): self._refuse("texto formatado")
    def __bytes__(self): self._refuse("bytes")
    def __len__(self): self._refuse("coleção (tamanho)")
    def __iter__(self): self._refuse("coleção (iteração)")
    def __contains__(self, item): self._refuse("coleção (pertinência)")
    def __getitem__(self, key): self._refuse("coleção ou dicionário (leitura)")
    def __setitem__(self, key, value): self._refuse("coleção ou dicionário (escrita)")
    def __delitem__(self, key): self._refuse("coleção ou dicionário (remoção)")
    def __eq__(self, other): self._refuse("comparação de igualdade")
    def __ne__(self, other): self._refuse("comparação de igualdade")
    def __lt__(self, other): self._refuse("comparação numérica")
    def __le__(self, other): self._refuse("comparação numérica")
    def __gt__(self, other): self._refuse("comparação numérica")
    def __ge__(self, other): self._refuse("comparação numérica")
    def __add__(self, other): self._refuse("aritmética")
    __radd__ = __sub__ = __rsub__ = __mul__ = __rmul__ = __truediv__ = __rtruediv__ = __add__
    __floordiv__ = __rfloordiv__ = __mod__ = __rmod__ = __pow__ = __rpow__ = __add__
    def __neg__(self): self._refuse("aritmética")
    __pos__ = __abs__ = __neg__
    def __call__(self, *args, **kwargs): self._refuse("função")

    def __hash__(self) -> int:
        return hash(("UnresolvedPolicy", self.policy_id))

    def __getattr__(self, name: str):
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        kind = "dicionário" if name in {"get", "items", "keys", "values", "update", "setdefault", "pop"} else (
            "lista" if name in {"append", "extend", "insert", "remove", "index", "count", "sort"} else "objeto")
        self._refuse(f"{kind} (.{name})")

    def __copy__(self):
        return self

    def __deepcopy__(self, memo):
        return self

    def __reduce__(self):
        return (UnresolvedPolicy, (self.policy_id, self.token))


def _overrides_path() -> Path:
    custom = os.environ.get(_OVERRIDES_ENV)
    if custom:
        return Path(custom)
    return Path(__file__).resolve().parents[2] / "data" / "policy_overrides.json"


def _load_overrides() -> dict[str, Any]:
    """The overrides file, re-read whenever it changes on disk. A file that
    is unreadable, not JSON or whose root is not an object is ignored as a
    whole (recorded in the diagnostics), never partially applied."""
    global _cache, _cache_signature
    path = _overrides_path()
    path_key = str(path.resolve())
    try:
        stat = path.stat()
        signature: Optional[tuple[str, Optional[int], Optional[int]]] = (
            path_key,
            stat.st_mtime_ns,
            stat.st_size,
        )
    except OSError:
        signature = (path_key, None, None)
    with _state_lock:
        if _cache is not None and signature == _cache_signature:
            return _cache
        problems: list[dict[str, Any]] = []  # a changed file re-validates every value on use
        loaded: dict[str, Any] = {}
        if signature is not None:
            try:
                raw = json.loads(path.read_text(encoding="utf-8-sig"))
            except Exception as exc:
                problems.append({"scope": "file", "path": str(path), "problem": f"arquivo ilegível ou JSON inválido: {type(exc).__name__}"})
            else:
                if isinstance(raw, dict):
                    loaded = raw
                else:
                    problems.append({"scope": "file", "path": str(path), "problem": f"a raiz deve ser um objeto JSON, não {type(raw).__name__}"})
        _override_problems[:] = problems
        _cache, _cache_signature = loaded, signature
        return _cache


def _type_problem(value: Any, expected: Any) -> Optional[str]:
    """Why an override value cannot stand in for a setting whose default is
    `expected` (None when it can)."""
    if isinstance(value, str) and value.startswith("site_"):
        return "o override é um marcador site_..., não um valor"
    if expected is _MISSING:
        if isinstance(value, str) and value.strip().casefold() in {"true", "false", "yes", "no", "sim", "não", "nao"}:
            return "texto em lugar de verdadeiro/falso"
        return None
    if isinstance(expected, bool):
        return None if isinstance(value, bool) else f"esperado verdadeiro/falso, recebido {type(value).__name__}"
    if isinstance(expected, int):
        return None if isinstance(value, int) and not isinstance(value, bool) else f"esperado número inteiro, recebido {type(value).__name__}"
    if isinstance(expected, float):
        return None if isinstance(value, (int, float)) and not isinstance(value, bool) else f"esperado número, recebido {type(value).__name__}"
    if expected is None:
        return None
    if isinstance(expected, (list, tuple)):
        return None if isinstance(value, (list, tuple)) else f"esperado lista, recebido {type(value).__name__}"
    if not isinstance(value, type(expected)):
        return f"esperado {type(expected).__name__}, recebido {type(value).__name__}"
    return None


def _override(policy_id: str, expected: Any, *, expected_type: type[Any] | None = None) -> Any:
    overrides = _load_overrides()
    if policy_id not in overrides:
        return _MISSING
    value = overrides[policy_id]
    type_reference = expected
    if type_reference is _MISSING and expected_type is not None:
        type_reference = expected_type()
    problem = _type_problem(value, type_reference)
    if problem is None:
        if isinstance(type_reference, tuple) and isinstance(value, list):
            value = tuple(value)
        return copy.deepcopy(value)
    with _state_lock:
        item = {"scope": "value", "policy_id": policy_id, "problem": problem}
        if item not in _override_problems:
            _override_problems.append(item)
    return _INVALID


_INVALID = object()


def policy_dynamic_value(policy_id: str, computed_value: Any) -> Any:
    """computed_value unless a valid override exists for policy_id."""
    value = _override(policy_id, computed_value if computed_value is not None else _MISSING)
    if value is _MISSING or value is _INVALID:
        return computed_value
    return value


def policy_site_value(policy_id: str, site_value: Any, *, expected_type: type[Any] | None = None) -> Any:
    """Resolve a site-scoped setting (see the module docstring): a valid
    override, else the registered default (deep-copied, so callers may
    mutate what they get), else an UnresolvedPolicy that refuses any use.
    Callers without a registered default should provide expected_type so an
    override is still checked against the consumer's declared contract."""
    default = _SITE_DEFAULTS.get(policy_id, _MISSING)
    value = _override(policy_id, default, expected_type=expected_type)
    if value is _INVALID:
        # A wrong-typed override is not replaced by a guess: the setting is
        # reported as unresolved until the override is corrected.
        _record_unresolved(policy_id, str(site_value))
        return UnresolvedPolicy(policy_id, str(site_value))
    if value is not _MISSING:
        return value
    if default is not _MISSING:
        return copy.deepcopy(default)
    _record_unresolved(policy_id, str(site_value))
    return UnresolvedPolicy(policy_id, str(site_value))


def policy_runtime_value(policy_id: str, computed_value: Any = None) -> Any:
    return policy_dynamic_value(policy_id, computed_value)


def policy_value(policy_id: str, computed_value: Any = None) -> Any:
    return policy_dynamic_value(policy_id, computed_value)


def policy_object(policy_id: str, computed_value: Any = None) -> Any:
    return policy_dynamic_value(policy_id, computed_value)


def is_unresolved(value: Any) -> bool:
    return isinstance(value, UnresolvedPolicy)


def policy_diagnostics() -> dict[str, Any]:
    """What the configuration boundary has seen in this process: settings
    requested without a known value (and how code tried to use them),
    rejected overrides, and the provenance of the registered defaults."""
    _load_overrides()
    with _state_lock:
        unresolved = {key: {**value, "operations": list(value["operations"])} for key, value in _unresolved_uses.items()}
        problems = [dict(item) for item in _override_problems]
    return {
        "overrides_path": str(_overrides_path()),
        "override_count": len(_cache or {}),
        "override_problems": problems,
        "unresolved": unresolved,
        "registered_defaults": len(_SITE_DEFAULTS),
        "defaults_provenance": dict(DEFAULTS_PROVENANCE),
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
