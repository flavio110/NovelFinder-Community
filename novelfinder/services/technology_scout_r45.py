from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from novelfinder.services.consistency_fabric import atomic_text_write

import hashlib
import json
import os
import re
import time
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .resource_catalog_r30 import ResourceCatalogR30, sanitize_mapping
from .resource_live_discovery_r30 import CAPABILITY_QUERIES, ResourceLiveDiscoveryR30

VERSION = "4.5"
DEFAULT_LANES = (
    "web_search",
    "embeddings",
    "reranking",
    "text_generation",
    "translation",
    "speech_to_text",
    "text_to_speech",
    "vision",
    "image_generation",
)

CAPABILITY_TO_LANES = {"research": ()}

APPROVED_LICENSES = {
    "apache-2.0", "mit", "bsd-2-clause", "bsd-3-clause", "isc", "mpl-2.0",
    "cc-by-4.0", "cc-by-sa-4.0", "unlicense",
}
REVIEW_LICENSES = {
    "gpl-2.0", "gpl-3.0", "agpl-3.0", "lgpl-2.1", "lgpl-3.0",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + f".r45-{os.getpid()}.tmp")
    atomic_text_write(
        path,
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        domain="technology_scout_report",
        critical=False,
    )


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def _sha_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8", errors="replace")).hexdigest()


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, float(value)))


def _extract_license(item: dict[str, Any]) -> str | None:
    meta = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
    raw = meta.get("license")
    if raw:
        value = str(raw).strip().lower()
        if value and value not in {"other", "none", "noassertion", "unknown"}:
            return value
    for tag in meta.get("tags") or []:
        text = str(tag).strip().lower()
        if text.startswith("license:"):
            value = text.split(":", 1)[1].strip()
            if value:
                return value
    return None


def _model_billions(name: str) -> float | None:
    text = str(name or "").lower()
    matches = re.findall(r"(?<!\d)(\d+(?:\.\d+)?)\s*b(?:\b|[-_])", text)
    values = []
    for raw in matches:
        try:
            values.append(float(raw))
        except ValueError:
            pass
    return max(values) if values else None


@dataclass(frozen=True)
class ScoutConfig:
    enabled: bool = False
    public_network_enabled: bool = False
    local_interval_seconds: int = 21600
    remote_interval_seconds: int = 86400
    remote_lane_budget: int = 1
    max_remote_per_lane: int = 4
    timeout_seconds: float = 0.5
    shortlist_limit: int = 5
    handoff_limit: int = 1
    automatic_install: bool = False
    automatic_promotion: bool = False
    use_private_credentials: bool = False
    allow_paid_api: bool = False
    allow_account_creation: bool = False

    @classmethod
    def from_mapping(cls, value: dict[str, Any] | None) -> "ScoutConfig":
        data = dict(value or {})
        kwargs = {}
        for field in cls.__dataclass_fields__:
            if field in data:
                kwargs[field] = data[field]
        safe_when_unresolved = {
            "enabled": False,
            "public_network_enabled": False,
            "remote_lane_budget": 1,
            "timeout_seconds": 0.5,
            "shortlist_limit": 5,
            "handoff_limit": 1,
            "automatic_install": False,
            "automatic_promotion": False,
            "allow_paid_api": False,
            "allow_account_creation": False,
        }
        for name, fallback in safe_when_unresolved.items():
            kwargs.setdefault(name, fallback)
        cfg = cls(**kwargs)
        return ScoutConfig(
            enabled=bool(cfg.enabled),
            public_network_enabled=bool(cfg.public_network_enabled),
            local_interval_seconds=max(300, int(cfg.local_interval_seconds)),
            remote_interval_seconds=max(3600, int(cfg.remote_interval_seconds)),
            remote_lane_budget=max(1, min(9, int(cfg.remote_lane_budget))),
            max_remote_per_lane=max(1, min(8, int(cfg.max_remote_per_lane))),
            timeout_seconds=max(0.5, min(6.0, float(cfg.timeout_seconds))),
            shortlist_limit=max(5, min(100, int(cfg.shortlist_limit))),
            handoff_limit=max(1, min(10, int(cfg.handoff_limit))),
            automatic_install=False,
            automatic_promotion=False,
            use_private_credentials=False,
            allow_paid_api=False,
            allow_account_creation=False,
        )


class TechnologyScoutR45:
    def __init__(self, root: Path | str, *, catalog: ResourceCatalogR30 | None = None, discovery: ResourceLiveDiscoveryR30 | None = None) -> None:
        self.root = Path(root)
        self.settings_path = self.root / "data" / "settings" / "technology_scout_r45.json"
        self.state_path = self.root / "data" / "resource_intelligence" / "technology_scout_r45_state.json"
        self.report_path = self.root / "data" / "resource_intelligence" / "technology_scout_r45.json"
        self.report_md_path = self.root / "data" / "resource_intelligence" / "technology_scout_r45.md"
        self.handoff_path = self.root / "data" / "evolution" / "technology_scout_r45_handoff.json"
        self.catalog = catalog or ResourceCatalogR30(self.root / "data" / "resource_intelligence_r30.sqlite3")
        self.discovery = discovery or ResourceLiveDiscoveryR30()

    def config(self) -> ScoutConfig:
        return ScoutConfig.from_mapping(_read_json(self.settings_path))

    def _capability_graph_candidates(self) -> list[Path]:
        candidates = [
            self.root / "data" / "diagnostics" / "capability_graph_r391.json",
            self.root / "capability_graph_r391.json",
            self.root / "data" / "settings" / "technology_scout_r45_capability_graph_r391.json",
        ]
        diag = self.root / "data" / "diagnostics"
        if diag.is_dir():
            try:
                candidates.extend(sorted(diag.rglob("capability_graph_r391.json"), key=lambda p: p.stat().st_mtime, reverse=True))
            except OSError:
                pass
        return candidates

    def load_capability_graph(self) -> dict[str, list[str]]:
        for path in self._capability_graph_candidates():
            if not path.is_file():
                continue
            data = _read_json(path)
            caps = data.get("capabilities")
            if isinstance(caps, dict):
                normalized: dict[str, list[str]] = {}
                for key, modules in caps.items():
                    if isinstance(modules, list):
                        normalized[str(key)] = [str(x) for x in modules]
                if normalized:
                    return normalized
        return {}

    def capability_opportunities(self) -> list[dict[str, Any]]:
        graph = self.load_capability_graph()
        if not graph:
            return [{"system_capability": "research", "module_count": 0, "lanes": list(CAPABILITY_TO_LANES["research"]), "evidence": "fallback"}]
        rows = []
        for name, modules in graph.items():
            key = name.casefold()
            lanes: tuple[str, ...] = ()
            if key in CAPABILITY_TO_LANES:
                lanes = CAPABILITY_TO_LANES[key]
            else:
                guessed = []
                if "research" in key or "search" in key or "acquisition" in key:
                    guessed += ["web_search", "embeddings", "reranking"]
                if "translat" in key or "language" in key:
                    guessed += ["translation", "text_generation"]
                if "voice" in key or "audio" in key or "dubbing" in key:
                    guessed += ["speech_to_text", "text_to_speech"]
                if "vision" in key or "image" in key or "ocr" in key or "video" in key:
                    guessed += ["vision", "text_generation"]
                if "learn" in key or "memory" in key:
                    guessed += ["embeddings", "reranking"]
                lanes = tuple(dict.fromkeys(guessed))
            if lanes:
                rows.append({"system_capability": name, "module_count": len(modules), "lanes": list(lanes), "evidence": "r3.9.1"})
        rows.sort(key=lambda x: (x["module_count"], x["system_capability"]))
        return rows

    def _lane_order(self) -> list[str]:
        counts = {lane: 0 for lane in DEFAULT_LANES}
        for row in self.capability_opportunities():
            weight = 1.0 / max(1, int(row.get("module_count") or 0))
            for lane in row.get("lanes") or []:
                if lane in counts:
                    counts[lane] += weight
        research_boost = {'embeddings': 1.8, 'reranking': 1.7, 'text_generation': 1.5, 'web_search': 2.0}
        for lane, value in research_boost.items():
            counts[lane] += value
        return sorted(DEFAULT_LANES, key=lambda lane: (-counts[lane], DEFAULT_LANES.index(lane)))

    def _local_hardware(self) -> dict[str, Any]:
        items = []
        try:
            items.extend(self.discovery.discover_local_hardware())
            items.extend(self.discovery.discover_local_tools())
            items.extend(self.discovery.discover_local_model_servers())
        except Exception:
            pass
        max_vram = 0.0
        ram_gb = None
        for item in items:
            meta = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
            if item.get("kind") == "compute":
                try:
                    max_vram = policy_dynamic_value('dyn_d38c46d86d004c38145c181c', max(max_vram, float(meta.get("vram_mb") or 0.0)))
                except Exception:
                    pass
                if ram_gb is None and meta.get("ram_gb") is not None:
                    try:
                        ram_gb = policy_dynamic_value('dyn_3a3bdb9a471fa0d519cc3124', float(meta.get("ram_gb")))
                    except Exception:
                        pass
        return {"items": items, "max_vram_mb": max_vram or None, "ram_gb": ram_gb}

    def _discover_remote_public(self, lanes: Iterable[str]) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        # R4.5 deliberately calls only the public Hugging Face/GitHub discovery methods.
        # Provider manifests and private credentials are never touched by the scout.
        prior_token = os.environ.pop("GITHUB_TOKEN", None)
        try:
            for lane in lanes:
                if lane not in CAPABILITY_QUERIES:
                    continue
                try:
                    items.extend(self.discovery.discover_huggingface([lane]))
                except Exception:
                    pass
                try:
                    items.extend(self.discovery.discover_github([lane]))
                except Exception:
                    pass
        finally:
            if prior_token is not None:
                os.environ["GITHUB_TOKEN"] = prior_token
        return items

    def evaluate(self, item: dict[str, Any], hardware: dict[str, Any]) -> dict[str, Any]:
        safe = sanitize_mapping(item)
        meta = safe.get("metadata") if isinstance(safe.get("metadata"), dict) else {}
        license_id = _extract_license(safe)
        archived = bool(meta.get("archived"))
        local = bool(safe.get("local"))
        verification = _clamp(float(safe.get("verification_score") or 0.0))
        reliability = _clamp(float(safe.get("reliability") or 0.5))
        score = 0.30 * verification + 0.25 * reliability + (0.20 if local else 0.08)
        popularity = 0.0
        for key, scale in (("stars", 10000.0), ("likes", 1000.0), ("downloads", 1000000.0)):
            try:
                popularity = max(popularity, min(1.0, float(meta.get(key) or 0.0) / scale))
            except Exception:
                pass
        score += 0.15 * popularity

        if archived:
            license_state = "irrelevant_archived"
            score = 0.0
        elif local:
            license_state = "local_existing"
            score += 0.10
        elif license_id in APPROVED_LICENSES:
            license_state = "known_permissive"
            score += 0.12
        elif license_id in REVIEW_LICENSES:
            license_state = "review_required_copyleft"
            score = min(score, 0.72)
        elif license_id:
            license_state = "review_required_other"
            score = min(score, 0.68)
        else:
            license_state = "review_required_unknown"
            score = min(score, 0.58)

        billions = _model_billions(str(safe.get("name") or ""))
        vram_mb = policy_dynamic_value('dyn_cdfe7117c2a1193931b1be50', hardware.get("max_vram_mb"))
        hardware_fit = "unknown"
        if local:
            hardware_fit = "installed_local"
        elif billions is not None and vram_mb:
            # Very conservative inference estimate; this is a scout hint, not an execution gate.
            if billions <= 2.0 and float(vram_mb) >= 1800:
                hardware_fit = "likely_fit_quantized"
                score += 0.05
            elif billions <= 4.0 and float(vram_mb) >= 3500:
                hardware_fit = "possible_fit_quantized"
                score += 0.02
            else:
                hardware_fit = "local_gpu_tight_or_insufficient"
                score -= min(0.18, 0.02 * max(1.0, billions / 2.0))

        score = _clamp(score)
        if archived:
            decision = "reject_archived"
        elif local:
            decision = "existing_local_resource"
        elif license_state.startswith("review_required"):
            decision = "research_only_license_review"
        elif score >= 0.72:
            decision = "eligible_for_microbenchmark"
        elif score >= 0.52:
            decision = "watchlist"
        else:
            decision = "low_priority"

        return {
            "resource_id": safe.get("resource_id"),
            "source": safe.get("source"),
            "external_id": safe.get("external_id"),
            "kind": safe.get("kind"),
            "name": safe.get("name"),
            "provider": safe.get("provider"),
            "capabilities": list(safe.get("capabilities") or []),
            "official_url": meta.get("official_url"),
            "license": license_id,
            "license_state": license_state,
            "hardware_fit": hardware_fit,
            "parameter_billions_hint": billions,
            "verification_score": verification,
            "reliability": reliability,
            "popularity_score": round(popularity, 6),
            "fitness": round(score, 6),
            "decision": decision,
            "network_required": bool(safe.get("network_required")),
            "installed": bool(safe.get("installed")),
            "ready": bool(safe.get("ready")),
        }

    def _rotate_lanes(self, lane_order: list[str], state: dict[str, Any], budget: int) -> list[str]:
        if not lane_order:
            return []
        index = int(state.get("remote_lane_cursor") or 0) % len(lane_order)
        selected = [lane_order[(index + offset) % len(lane_order)] for offset in range(min(budget, len(lane_order)))]
        state["remote_lane_cursor"] = (index + len(selected)) % len(lane_order)
        return selected

    def scan(self, *, allow_network: bool | None = None, force: bool = False) -> dict[str, Any]:
        cfg = self.config()
        if not cfg.enabled:
            return {"version": VERSION, "state": "disabled", "network_used": False}
        now = time.time()
        state = _read_json(self.state_path)
        network_requested = policy_dynamic_value('dyn_4678df6266caa35b617e03d7', cfg.public_network_enabled if allow_network is None else bool(allow_network))
        local_due = force or (now - float(state.get("last_local_scan_epoch") or 0.0) >= cfg.local_interval_seconds)
        remote_due = network_requested and (force or (now - float(state.get("last_remote_scan_epoch") or 0.0) >= cfg.remote_interval_seconds))

        hardware = self._local_hardware()
        items = list(hardware.get("items") or []) if local_due else []
        lane_order = self._lane_order()
        remote_lanes: list[str] = []
        if remote_due:
            remote_lanes = self._rotate_lanes(lane_order, state, cfg.remote_lane_budget)
            self.discovery.timeout = policy_dynamic_value('dyn_7b33a7762075fc5df18217a4', cfg.timeout_seconds)
            self.discovery.max_remote_per_lane = cfg.max_remote_per_lane
            items.extend(self._discover_remote_public(remote_lanes))

        unique: dict[str, dict[str, Any]] = {}
        for item in items:
            try:
                resource_id = policy_dynamic_value('dyn_a6ff24f3367a4f7d30286491', self.catalog.upsert_resource(item))
                stored = self.catalog.get(resource_id) or item
                stored["resource_id"] = resource_id
                unique[resource_id] = stored
            except Exception:
                continue

        evaluated = [self.evaluate(item, hardware) for item in unique.values()]
        evaluated.sort(key=lambda row: (-float(row.get("fitness") or 0.0), str(row.get("name") or "")))
        shortlist = evaluated[: cfg.shortlist_limit]
        handoff = [row for row in shortlist if row["decision"] in {"eligible_for_microbenchmark", "watchlist"}][: cfg.handoff_limit]
        if local_due:
            state["last_local_scan_epoch"] = now
        if remote_due:
            state["last_remote_scan_epoch"] = now
        state.update({
            "version": VERSION,
            "updated_at": utc_now(),
            "last_network_used": bool(remote_due),
            "last_remote_lanes": remote_lanes,
            "last_discovered_count": len(unique),
            "last_shortlist_count": len(shortlist),
        })
        _atomic_json(self.state_path, state)

        report = {
            "version": VERSION,
            "generated_at": utc_now(),
            "state": "scanned" if (local_due or remote_due) else "not_due",
            "network_used": bool(remote_due),
            "network_scope": "public_huggingface_github_only" if remote_due else "none",
            "private_credentials_used": False,
            "paid_api_used": False,
            "account_creation": False,
            "automatic_install": False,
            "automatic_promotion": False,
            "stable_mutation": False,
            "capability_graph_count": len(self.load_capability_graph()),
            "capability_opportunities": self.capability_opportunities(),
            "lane_order": lane_order,
            "remote_lanes_scanned": remote_lanes,
            "hardware": {"max_vram_mb": hardware.get("max_vram_mb"), "ram_gb": hardware.get("ram_gb"), "local_items": len(hardware.get("items") or [])},
            "discovered_this_scan": len(unique),
            "shortlist": shortlist,
            "handoff": handoff,
            "config_effective": asdict(cfg),
        }
        _atomic_json(self.report_path, report)
        handoff_doc = {
            "version": VERSION,
            "generated_at": report["generated_at"],
            "purpose": "R4.0/R4.1/R4.2/R4.3/R4.4 evidence input only",
            "automatic_install": False,
            "automatic_promotion": False,
            "candidates": handoff,
            "source_report_sha256": _sha_text(json.dumps(report, ensure_ascii=False, sort_keys=True)),
        }
        _atomic_json(self.handoff_path, handoff_doc)
        self._write_markdown(report)
        return report

    def _write_markdown(self, report: dict[str, Any]) -> None:
        lines = [
            "# NovelFinder Technology Scout R4.5",
            "",
            f"Generated: {report.get('generated_at')}",
            f"Network used: {report.get('network_used')}",
            f"Capability graph entries: {report.get('capability_graph_count')}",
            f"Discovered this scan: {report.get('discovered_this_scan')}",
            "",
            "## Shortlist",
            "",
        ]
        for row in report.get("shortlist") or []:
            lines.append(f"- {row.get('name')} | {row.get('decision')} | fitness={row.get('fitness')} | license={row.get('license_state')} | fit={row.get('hardware_fit')}")
        lines.extend([
            "",
            "## Safety contract",
            "",
            "- discovery only; no automatic installation",
            "- no automatic Stable promotion",
            "- no account creation or paid API",
            "- private credentials are not used by R4.5 public scouting",
            "- unknown licenses remain research-only",
            "",
        ])
        self.report_md_path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.report_md_path.with_name(self.report_md_path.name + f".r45-{os.getpid()}.tmp")
        atomic_text_write(
            self.report_md_path,
            "\n".join(lines),
            domain="technology_scout_report",
            critical=False,
        )

    def status(self) -> dict[str, Any]:
        return {
            "version": VERSION,
            "config": asdict(self.config()),
            "state": _read_json(self.state_path),
            "report": _read_json(self.report_path),
            "handoff": _read_json(self.handoff_path),
        }
