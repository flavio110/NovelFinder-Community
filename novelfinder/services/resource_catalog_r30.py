from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import hashlib
import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional

VERSION = "3.0"
SCHEMA_VERSION = 1
_SECRET_MARKERS = ("api_key", "apikey", "token", "secret", "password", "authorization", "credential")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def project_root() -> Path:
    env = os.environ.get("NOVELFINDER_HOME")
    if env:
        return Path(env).expanduser().resolve()
    return Path(__file__).resolve().parents[2]


def default_db_path() -> Path:
    env = os.environ.get("NOVELFINDER_RESOURCE_DB")
    if env:
        return Path(env).expanduser().resolve()
    return project_root() / "data" / "resource_intelligence_r30.sqlite3"


def _safe_value(value: Any, key: str = "") -> Any:
    kl = key.lower()
    if any(marker in kl for marker in _SECRET_MARKERS):
        if kl.endswith("_env") or kl.endswith("_env_var") or kl in {"credential_env", "api_key_env"}:
            return str(value) if value is not None else None
        return "[REDACTED]" if value not in (None, "") else value
    if isinstance(value, dict):
        return {str(k): _safe_value(v, str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_safe_value(v, key) for v in value]
    if isinstance(value, bytes):
        return "[BYTES]"
    return value


def sanitize_mapping(data: Dict[str, Any]) -> Dict[str, Any]:
    return {str(k): _safe_value(v, str(k)) for k, v in dict(data or {}).items()}


def stable_resource_id(source: str, external_id: str, kind: str) -> str:
    raw = f"{source.strip().lower()}|{external_id.strip()}|{kind.strip().lower()}".encode("utf-8")
    return "r30_" + hashlib.sha256(raw).hexdigest()[:24]


class ResourceCatalogR30:
    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = Path(db_path or default_db_path())
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=20)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._lock, self._conn() as conn:
            conn.executescript(
                """
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS resources (
                    resource_id TEXT PRIMARY KEY,
                    source TEXT NOT NULL,
                    external_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    name TEXT NOT NULL,
                    provider TEXT,
                    status TEXT NOT NULL DEFAULT 'discovered',
                    capabilities_json TEXT NOT NULL DEFAULT '[]',
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    first_seen TEXT NOT NULL,
                    last_seen TEXT NOT NULL,
                    verification_score REAL NOT NULL DEFAULT 0.0,
                    reliability REAL NOT NULL DEFAULT 0.5,
                    quality REAL NOT NULL DEFAULT 0.5,
                    latency_ms REAL,
                    estimated_cost REAL,
                    local INTEGER NOT NULL DEFAULT 0,
                    network_required INTEGER NOT NULL DEFAULT 0,
                    installed INTEGER NOT NULL DEFAULT 0,
                    ready INTEGER NOT NULL DEFAULT 0,
                    UNIQUE(source, external_id, kind)
                );
                CREATE INDEX IF NOT EXISTS idx_resources_status ON resources(status);
                CREATE INDEX IF NOT EXISTS idx_resources_kind ON resources(kind);
                CREATE TABLE IF NOT EXISTS observations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    resource_id TEXT NOT NULL,
                    observed_at TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    success INTEGER,
                    wall_ms REAL,
                    throughput REAL,
                    quality REAL,
                    cost REAL,
                    details_json TEXT NOT NULL DEFAULT '{}',
                    signature TEXT,
                    UNIQUE(resource_id, signature)
                );
                CREATE TABLE IF NOT EXISTS acquisition_plans (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    resource_id TEXT NOT NULL,
                    planned_at TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    plan_json TEXT NOT NULL DEFAULT '{}'
                );
                CREATE TABLE IF NOT EXISTS broker_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    capability TEXT NOT NULL,
                    selected_resource_id TEXT,
                    candidates_json TEXT NOT NULL DEFAULT '[]'
                );
                """
            )
            conn.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('schema_version', ?)", (str(SCHEMA_VERSION),))
            conn.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('component_version', ?)", (VERSION,))

    def upsert_resource(self, resource: Dict[str, Any]) -> str:
        data = sanitize_mapping(resource)
        source = str(data.get("source") or "unknown").strip().lower()
        external_id = str(data.get("external_id") or data.get("name") or "unknown").strip()
        kind = str(data.get("kind") or "unknown").strip().lower()
        resource_id = policy_dynamic_value('dyn_899f67a42a540d78b2e280e8', str(data.get("resource_id") or stable_resource_id(source, external_id, kind)))
        name = str(data.get("name") or external_id)
        provider = policy_dynamic_value('dyn_6db7081017124df162a3165c', data.get("provider"))
        status = str(data.get("status") or "discovered")
        capabilities = sorted({str(x) for x in data.get("capabilities", []) if str(x).strip()})
        metadata = sanitize_mapping(data.get("metadata") or {})
        now = utc_now()
        values = (
            resource_id, source, external_id, kind, name, provider, status,
            json.dumps(capabilities, ensure_ascii=False, sort_keys=True),
            json.dumps(metadata, ensure_ascii=False, sort_keys=True),
            now, now,
            float(data.get("verification_score", 0.0) or 0.0),
            float(data.get("reliability", 0.5) or 0.5),
            float(data.get("quality", 0.5) or 0.5),
            data.get("latency_ms"), data.get("estimated_cost"),
            1 if data.get("local") else 0,
            1 if data.get("network_required") else 0,
            1 if data.get("installed") else 0,
            1 if data.get("ready") else 0,
        )
        with self._lock, self._conn() as conn:
            conn.execute(
                """
                INSERT INTO resources(
                    resource_id,source,external_id,kind,name,provider,status,
                    capabilities_json,metadata_json,first_seen,last_seen,
                    verification_score,reliability,quality,latency_ms,estimated_cost,
                    local,network_required,installed,ready
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(resource_id) DO UPDATE SET
                    name=excluded.name,
                    provider=excluded.provider,
                    status=excluded.status,
                    capabilities_json=excluded.capabilities_json,
                    metadata_json=excluded.metadata_json,
                    last_seen=excluded.last_seen,
                    verification_score=excluded.verification_score,
                    reliability=excluded.reliability,
                    quality=excluded.quality,
                    latency_ms=COALESCE(excluded.latency_ms,resources.latency_ms),
                    estimated_cost=COALESCE(excluded.estimated_cost,resources.estimated_cost),
                    local=excluded.local,
                    network_required=excluded.network_required,
                    installed=MAX(resources.installed,excluded.installed),
                    ready=MAX(resources.ready,excluded.ready)
                """,
                values,
            )
        return resource_id

    def get(self, resource_id: str) -> Optional[Dict[str, Any]]:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM resources WHERE resource_id=?", (resource_id,)).fetchone()
        return self._row_to_dict(row) if row else None

    def list_resources(
        self,
        capability: Optional[str] = None,
        status: Optional[str] = None,
        ready_only: bool = False,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        args: List[Any] = []
        if status:
            clauses.append("status=?")
            args.append(status)
        if ready_only:
            clauses.append("ready=1")
        sql = "SELECT * FROM resources"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY ready DESC, verification_score DESC, reliability DESC, last_seen DESC LIMIT ?"
        args.append(max(1, min(int(limit), 5000)))
        with self._conn() as conn:
            rows = conn.execute(sql, args).fetchall()
        items = [self._row_to_dict(r) for r in rows]
        if capability:
            cap = capability.strip().lower()
            items = [r for r in items if cap in {c.lower() for c in r.get("capabilities", [])}]
        return items

    def set_state(self, resource_id: str, **fields: Any) -> None:
        allowed = {
            "status", "verification_score", "reliability", "quality", "latency_ms",
            "estimated_cost", "local", "network_required", "installed", "ready",
        }
        updates = []
        args: List[Any] = []
        for key, value in fields.items():
            if key not in allowed:
                continue
            if key in {"local", "network_required", "installed", "ready"}:
                value = 1 if value else 0
            updates.append(f"{key}=?")
            args.append(value)
        if not updates:
            return
        updates.append("last_seen=?")
        args.append(utc_now())
        args.append(resource_id)
        with self._lock, self._conn() as conn:
            conn.execute(f"UPDATE resources SET {', '.join(updates)} WHERE resource_id=?", args)

    def record_plan(self, resource_id: str, decision: str, reason: str, plan: Dict[str, Any]) -> None:
        safe_plan = sanitize_mapping(plan)
        with self._lock, self._conn() as conn:
            conn.execute(
                "INSERT INTO acquisition_plans(resource_id,planned_at,decision,reason,plan_json) VALUES(?,?,?,?,?)",
                (resource_id, utc_now(), decision, reason, json.dumps(safe_plan, ensure_ascii=False, sort_keys=True)),
            )

    def record_observation(self, resource_id: str, event_type: str, *, success: Optional[bool] = None,
                           wall_ms: Optional[float] = None, throughput: Optional[float] = None,
                           quality: Optional[float] = None, cost: Optional[float] = None,
                           details: Optional[Dict[str, Any]] = None, signature: Optional[str] = None) -> bool:
        safe_details = sanitize_mapping(details or {})
        with self._lock, self._conn() as conn:
            try:
                conn.execute(
                    """
                    INSERT INTO observations(resource_id,observed_at,event_type,success,wall_ms,throughput,quality,cost,details_json,signature)
                    VALUES(?,?,?,?,?,?,?,?,?,?)
                    """,
                    (resource_id, utc_now(), event_type, None if success is None else int(bool(success)), wall_ms,
                     throughput, quality, cost, json.dumps(safe_details, ensure_ascii=False, sort_keys=True), signature),
                )
                return True
            except sqlite3.IntegrityError:
                return False

    def record_broker_run(self, capability: str, selected_resource_id: Optional[str], candidates: Iterable[Dict[str, Any]]) -> None:
        safe = sanitize_mapping({"items": list(candidates)})["items"]
        with self._lock, self._conn() as conn:
            conn.execute(
                "INSERT INTO broker_runs(created_at,capability,selected_resource_id,candidates_json) VALUES(?,?,?,?)",
                (utc_now(), capability, selected_resource_id, json.dumps(safe, ensure_ascii=False, sort_keys=True)),
            )

    def summary(self) -> Dict[str, Any]:
        with self._conn() as conn:
            total = conn.execute("SELECT COUNT(*) FROM resources").fetchone()[0]
            ready = conn.execute("SELECT COUNT(*) FROM resources WHERE ready=1").fetchone()[0]
            installed = conn.execute("SELECT COUNT(*) FROM resources WHERE installed=1").fetchone()[0]
            local = conn.execute("SELECT COUNT(*) FROM resources WHERE local=1").fetchone()[0]
            by_status = {r[0]: r[1] for r in conn.execute("SELECT status,COUNT(*) FROM resources GROUP BY status").fetchall()}
            by_kind = {r[0]: r[1] for r in conn.execute("SELECT kind,COUNT(*) FROM resources GROUP BY kind").fetchall()}
        return {
            "version": VERSION,
            "database": str(self.db_path),
            "resources": total,
            "ready": ready,
            "installed": installed,
            "local": local,
            "by_status": by_status,
            "by_kind": by_kind,
        }

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        d["capabilities"] = json.loads(d.pop("capabilities_json") or "[]")
        d["metadata"] = json.loads(d.pop("metadata_json") or "{}")
        for k in ("local", "network_required", "installed", "ready"):
            d[k] = bool(d.get(k))
        return d
