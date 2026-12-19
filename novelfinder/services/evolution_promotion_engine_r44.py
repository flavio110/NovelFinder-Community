from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import hashlib
import json
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from novelfinder.services.review_queue import ReviewQueueStore
from novelfinder.services.safe_io import atomic_write_bytes, atomic_write_json


VERSION = "4.4.0"
REVIEW_CATEGORY = "evolution_promotion_r44"
BLOCKED_EXACT = {
    "CODE_MANIFEST_V09114_R32.json",
    "novelfinder/__init__.py",
    "novelfinder/release.py",
}
BLOCKED_PARTS = {
    ".env",
    "backups",
    "cookies",
    "credentials",
    "data",
    "media",
    "models",
    "secrets",
    "tokens",
    "venv",
    "__pycache__",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _clean(value: Any, maximum: int = 1200) -> str:
    return " ".join(str(value or "").split())[:maximum]


def _redact(value: Any, *, key: str = "", depth: int = 0) -> Any:
    markers = ("token", "secret", "password", "cookie", "api_key", "credential")
    if any(marker in str(key).casefold() for marker in markers):
        return "[REDACTED]"
    if depth >= 6:
        return "[TRUNCATED]"
    if isinstance(value, dict):
        return {
            _clean(name, 120): _redact(item, key=str(name), depth=depth + 1)
            for name, item in list(value.items())[:120]
        }
    if isinstance(value, (list, tuple)):
        return [_redact(item, depth=depth + 1) for item in list(value)[:120]]
    if isinstance(value, str):
        return _clean(value, 1800)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return _clean(value, 500)


def _canonical_hash(value: Any) -> str:
    payload = json.dumps(
        _redact(value), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


@dataclass(frozen=True)
class PromotionPolicy:
    enabled: bool = field(default_factory=lambda: policy_site_value('legacy.novelfinder.services.evolution_promotion_engine_r44.enabled.L84', 'site_6a708db9853db40e61117629', expected_type=bool))
    automatic_review_preparation: bool = field(default_factory=lambda: policy_site_value('legacy.novelfinder.services.evolution_promotion_engine_r44.automatic_review_preparation.L85', 'site_323633bd51dbd1dd476e3baa', expected_type=bool))
    maximum_reviews_per_cycle: int = 1
    maximum_files_per_promotion: int = 3
    human_approval_required: bool = True
    automatic_promotion: bool = False
    network_during_promotion: bool = False
    external_spending: bool = False
    identity_mutation: bool = False
    configuration_without_consumer_mapping: bool = False

    def normalized(self) -> "PromotionPolicy":
        return PromotionPolicy(
            enabled=bool(self.enabled),
            automatic_review_preparation=bool(self.automatic_review_preparation),
            maximum_reviews_per_cycle=max(1, min(2, int(self.maximum_reviews_per_cycle))),
            maximum_files_per_promotion=max(1, min(3, int(self.maximum_files_per_promotion))),
            human_approval_required=True,
            automatic_promotion=False,
            network_during_promotion=False,
            external_spending=False,
            identity_mutation=False,
            configuration_without_consumer_mapping=False,
        )


class EvolutionPromotionEngine:
    """Promote only R4.3.1 winners after a plan-bound human approval."""

    def __init__(self, root: Path | str, database: Path | None = None) -> None:
        self.root = Path(root).resolve()
        self.base = self.root / "data" / "evolution_promotion_r44"
        self.database = database or self.base / "promotions.sqlite"
        self.policy_path = policy_dynamic_value('dyn_16b06a379875bce113271259', self.root / "data" / "settings" / "evolution_promotion_r44.json")
        self.review = ReviewQueueStore(self.base / "review_queue.sqlite")
        self.base.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def policy(self) -> PromotionPolicy:
        try:
            value = json.loads(self.policy_path.read_text(encoding="utf-8-sig"))
            raw = value if isinstance(value, dict) else {}
        except (OSError, UnicodeError, ValueError, TypeError):
            raw = {}
        defaults = asdict(PromotionPolicy())
        selected = {name: raw.get(name, default) for name, default in defaults.items()}
        try:
            return PromotionPolicy(**selected).normalized()
        except (TypeError, ValueError):
            return PromotionPolicy().normalized()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database, timeout=20)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=20000")
        try:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=NORMAL")
        except sqlite3.DatabaseError:
            pass
        return connection

    @contextmanager
    def _connection(self):
        connection = self._connect()
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS evolution_promotions(
                    promotion_id TEXT PRIMARY KEY,
                    candidate_id TEXT NOT NULL UNIQUE,
                    kind TEXT NOT NULL,
                    status TEXT NOT NULL,
                    review_item_id TEXT NOT NULL DEFAULT '',
                    plan_sha256 TEXT NOT NULL,
                    plan_json TEXT NOT NULL DEFAULT '{}',
                    approval_json TEXT NOT NULL DEFAULT '{}',
                    result_json TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_evolution_promotions_status
                ON evolution_promotions(status, updated_at DESC);
                """
            )

    @staticmethod
    def _serialized(value: Any) -> str:
        return json.dumps(_redact(value), ensure_ascii=False, default=str)[:100000]

    @staticmethod
    def _row(row: sqlite3.Row | None) -> dict[str, Any]:
        if row is None:
            return {}
        item = dict(row)
        for name in ("plan_json", "approval_json", "result_json"):
            try:
                item[name[:-5]] = json.loads(str(item.pop(name) or "{}"))
            except (TypeError, ValueError):
                item[name[:-5]] = {}
        return item

    def get(self, promotion_id: str) -> dict[str, Any]:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM evolution_promotions WHERE promotion_id=?",
                (str(promotion_id),),
            ).fetchone()
        return self._row(row)

    def _get_candidate_promotion(self, candidate_id: str) -> dict[str, Any]:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM evolution_promotions WHERE candidate_id=?",
                (str(candidate_id),),
            ).fetchone()
        return self._row(row)

    def _insert(
        self,
        *,
        candidate_id: str,
        kind: str,
        status: str,
        review_item_id: str,
        plan: dict[str, Any],
    ) -> dict[str, Any]:
        plan_hash = _canonical_hash(plan)
        promotion_id = "r44-" + hashlib.sha256(
            f"{candidate_id}:{plan_hash}".encode("utf-8")
        ).hexdigest()[:20]
        now = time.time()
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO evolution_promotions(
                    promotion_id, candidate_id, kind, status, review_item_id,
                    plan_sha256, plan_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(candidate_id) DO NOTHING
                """,
                (
                    promotion_id,
                    candidate_id,
                    _clean(kind, 80),
                    _clean(status, 80),
                    _clean(review_item_id, 80),
                    plan_hash,
                    self._serialized(plan),
                    now,
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM evolution_promotions WHERE candidate_id=?",
                (candidate_id,),
            ).fetchone()
        return self._row(row)

    def _update(
        self,
        promotion_id: str,
        *,
        status: str,
        approval: dict[str, Any] | None = None,
        result: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        current = self.get(promotion_id)
        if not current:
            raise KeyError(promotion_id)
        with self._connection() as connection:
            connection.execute(
                """
                UPDATE evolution_promotions
                SET status=?, approval_json=?, result_json=?, updated_at=?
                WHERE promotion_id=?
                """,
                (
                    _clean(status, 80),
                    self._serialized(approval if approval is not None else current.get("approval")),
                    self._serialized(result if result is not None else current.get("result")),
                    time.time(),
                    str(promotion_id),
                ),
            )
        return self.get(promotion_id)

    @staticmethod
    def _safe_source_path(value: str) -> str:
        text = str(value or "").replace("\\", "/").strip().lstrip("/")
        pure = PurePosixPath(text)
        if not text or pure.is_absolute() or ".." in pure.parts:
            raise ValueError("caminho de promocao inseguro")
        if text in BLOCKED_EXACT:
            raise ValueError("arquivo de identidade Stable bloqueado")
        if not text.endswith(".py") or not (
            text.startswith("novelfinder/") or text.startswith("pages/")
        ):
            raise ValueError("somente fontes Python do NovelFinder podem ser promovidos")
        if any(part.casefold() in BLOCKED_PARTS for part in pure.parts):
            raise ValueError("caminho sensivel bloqueado")
        return pure.as_posix()

    def _canary(self, candidate_id: str) -> dict[str, Any]:
        from novelfinder.services.shadow_canary_runtime_r43 import ShadowCanaryRuntime

        for item in ShadowCanaryRuntime(self.root).summary(limit=500).get("canaries") or []:
            if str(item.get("candidate_id") or "") == str(candidate_id):
                return dict(item)
        return {}

    @staticmethod
    def _canary_evidence(canary: dict[str, Any]) -> dict[str, Any]:
        return {
            "candidate_id": canary.get("candidate_id"),
            "kind": canary.get("kind"),
            "status": canary.get("status"),
            "baseline": canary.get("baseline") or {},
            "candidate": canary.get("candidate") or {},
            "decision": canary.get("decision") or {},
        }

    def _source_plan(
        self, candidate: dict[str, Any], canary: dict[str, Any]
    ) -> dict[str, Any]:
        manifest = dict(candidate.get("manifest") or {})
        changes = list(manifest.get("changes") or [])
        policy = policy_dynamic_value('dyn_aff6077ce3001b078b5b7bdf', self.policy())
        if not changes or len(changes) > policy.maximum_files_per_promotion:
            raise RuntimeError("quantidade de arquivos fora do limite de promocao")
        worktree = Path(str(manifest.get("worktree") or "")).resolve()
        lab_root = self.root / "data" / "evolution_mutation_lab_r41" / "candidates"
        try:
            worktree.relative_to(lab_root.resolve())
        except ValueError as exc:
            raise RuntimeError("worktree fora do Mutation Lab") from exc
        planned: list[dict[str, Any]] = []
        for change in changes:
            relative = self._safe_source_path(str(change.get("path") or ""))
            stable = (self.root / relative).resolve()
            source = (worktree / relative).resolve()
            stable.relative_to(self.root)
            source.relative_to(worktree)
            before = str(change.get("before_sha256") or "").casefold()
            after = str(change.get("after_sha256") or "").casefold()
            if not stable.is_file() or sha256(stable).casefold() != before:
                raise RuntimeError(f"Stable mudou desde a candidata: {relative}")
            if not source.is_file() or sha256(source).casefold() != after:
                raise RuntimeError(f"candidata mudou depois do canario: {relative}")
            planned.append(
                {
                    "path": relative,
                    "before_sha256": before,
                    "after_sha256": after,
                    "candidate_source": str(source),
                }
            )
        evidence = self._canary_evidence(canary)
        return {
            "version": VERSION,
            "candidate_id": candidate.get("candidate_id"),
            "kind": "source_shadow",
            "hypothesis": _clean(candidate.get("hypothesis"), 2000),
            "changes": planned,
            "canary_evidence_sha256": _canonical_hash(evidence),
            "human_approval_required": True,
            "automatic_promotion": False,
            "network_used": False,
            "identity_mutation": False,
            "prepared_at": utc_now(),
        }

    def _configuration_plan(
        self, candidate: dict[str, Any], canary: dict[str, Any]
    ) -> dict[str, Any]:
        proposal = dict((candidate.get("manifest") or {}).get("proposal") or {})
        changes = list((proposal.get("canary") or {}).get("changes") or [])[:3]
        return {
            "version": VERSION,
            "candidate_id": candidate.get("candidate_id"),
            "kind": "configuration_shadow",
            "hypothesis": _clean(candidate.get("hypothesis"), 2000),
            "changes": _redact(changes),
            "canary_evidence_sha256": _canonical_hash(self._canary_evidence(canary)),
            "consumer_mapping_present": False,
            "promotion_blocked": True,
            "reason": "explicit_consumer_mapping_required",
            "automatic_promotion": False,
            "prepared_at": utc_now(),
        }

    def prepare(self, canary: dict[str, Any]) -> dict[str, Any]:
        candidate_id = str(canary.get("candidate_id") or "")
        if not candidate_id:
            raise ValueError("canario sem candidata")
        existing = self._get_candidate_promotion(candidate_id)
        if existing:
            return existing
        decision = dict(canary.get("decision") or {})
        if str(canary.get("status") or "") != "canary_passed" or not bool(
            decision.get("eligible_for_r44_review")
        ):
            raise RuntimeError("canario nao aprovado para R4.4")
        from novelfinder.services.mutation_lab_r41 import MutationLab

        candidate = MutationLab(self.root).get(candidate_id)
        if not candidate:
            raise RuntimeError("candidata do Mutation Lab ausente")
        kind = str(candidate.get("kind") or "")
        if kind == "source_shadow":
            plan = self._source_plan(candidate, canary)
            plan_hash = _canonical_hash(plan)
            item = self.review.enqueue(
                category=REVIEW_CATEGORY,
                reference=f"{candidate_id}:{plan_hash}",
                title=f"Promover melhoria {candidate_id}",
                summary=_clean(candidate.get("hypothesis"), 1000),
                reason="A candidata passou R4.2 e R4.3.1; a alteracao do Stable exige sua aprovacao.",
                payload={
                    "candidate_id": candidate_id,
                    "plan_sha256": plan_hash,
                    "files": [change["path"] for change in plan["changes"]],
                    "automatic_promotion": False,
                },
            )
            return self._insert(
                candidate_id=candidate_id,
                kind=kind,
                status="awaiting_human",
                review_item_id=str(item.get("item_id") or ""),
                plan=plan,
            )
        if kind == "configuration_shadow":
            plan = self._configuration_plan(candidate, canary)
            return self._insert(
                candidate_id=candidate_id,
                kind=kind,
                status="awaiting_consumer_mapping",
                review_item_id="",
                plan=plan,
            )
        raise RuntimeError("tipo de candidata nao suportado")

    def prepare_pending(self, maximum: int | None = None) -> dict[str, Any]:
        policy = policy_dynamic_value('dyn_6fa827c4002a73a1ee028016', self.policy())
        if not policy.enabled or not policy.automatic_review_preparation:
            return {"version": VERSION, "state": "disabled", "prepared": 0}
        from novelfinder.services.shadow_canary_runtime_r43 import ShadowCanaryRuntime

        limit = policy_dynamic_value('dyn_bb945f36cfbb089c866fe386', min(
            policy.maximum_reviews_per_cycle,
            max(1, int(maximum or policy.maximum_reviews_per_cycle)),
        ))
        prepared: list[dict[str, Any]] = []
        for canary in ShadowCanaryRuntime(self.root).summary(limit=500).get("canaries") or []:
            candidate_id = str(canary.get("candidate_id") or "")
            decision = dict(canary.get("decision") or {})
            if str(canary.get("status") or "") != "canary_passed":
                continue
            if not bool(decision.get("eligible_for_r44_review")):
                continue
            if self._get_candidate_promotion(candidate_id):
                continue
            try:
                prepared.append(self.prepare(dict(canary)))
            except Exception as exc:
                prepared.append(
                    self._insert(
                        candidate_id=candidate_id,
                        kind=str(canary.get("kind") or ""),
                        status="preparation_failed",
                        review_item_id="",
                        plan={
                            "candidate_id": candidate_id,
                            "error_type": type(exc).__name__,
                            "error": _clean(exc),
                            "automatic_promotion": False,
                        },
                    )
                )
            if len(prepared) >= limit:
                break
        return {
            "version": VERSION,
            "state": "completed",
            "prepared": len(prepared),
            "results": [
                {
                    "promotion_id": item.get("promotion_id"),
                    "candidate_id": item.get("candidate_id"),
                    "status": item.get("status"),
                }
                for item in prepared
            ],
            "automatic_promotion": False,
            "stable_mutation": False,
            "network_used": False,
        }

    def decide(self, promotion_id: str, approved: bool, note: str = "") -> dict[str, Any]:
        item = self.get(promotion_id)
        if not item:
            raise KeyError(promotion_id)
        if str(item.get("status") or "") not in {"awaiting_human", "approved", "rejected"}:
            raise RuntimeError("promocao nao esta aguardando decisao")
        review_item_id = str(item.get("review_item_id") or "")
        if not review_item_id:
            raise RuntimeError("revisao humana ausente")
        status = "approved" if bool(approved) else "rejected"
        self.review.decide(review_item_id, status, note)
        approval = {
            "decision": status,
            "plan_sha256": item.get("plan_sha256"),
            "review_item_id": review_item_id,
            "note": _clean(note, 1000),
            "decided_at": utc_now(),
            "explicit_human_decision": True,
        }
        return self._update(promotion_id, status=status, approval=approval)

    def _validate_current_plan(self, item: dict[str, Any]) -> None:
        plan = dict(item.get("plan") or {})
        if _canonical_hash(plan) != str(item.get("plan_sha256") or ""):
            raise RuntimeError("plano mudou depois da revisao")
        approval = dict(item.get("approval") or {})
        if approval.get("decision") != "approved" or not approval.get(
            "explicit_human_decision"
        ):
            raise RuntimeError("aprovacao humana explicita ausente")
        if str(approval.get("plan_sha256") or "") != str(item.get("plan_sha256") or ""):
            raise RuntimeError("aprovacao pertence a outro plano")
        review_status = self.review.get(str(item.get("review_item_id") or "")).get("status")
        if review_status != "approved":
            raise RuntimeError("fila de revisao nao confirma a aprovacao")
        canary = self._canary(str(item.get("candidate_id") or ""))
        if not canary:
            raise RuntimeError("evidencia R4.3.1 desapareceu")
        if _canonical_hash(self._canary_evidence(canary)) != str(
            plan.get("canary_evidence_sha256") or ""
        ):
            raise RuntimeError("evidencia R4.3.1 mudou depois da aprovacao")

    def _backup(self, item: dict[str, Any]) -> tuple[Path, dict[str, Any]]:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        backup = (
            self.root
            / "backups"
            / "stable_101_evolution_promotion_r44"
            / str(item["promotion_id"])
            / stamp
        )
        backup.mkdir(parents=True, exist_ok=False)
        records: list[dict[str, Any]] = []
        for change in list((item.get("plan") or {}).get("changes") or []):
            relative = self._safe_source_path(str(change.get("path") or ""))
            source = (self.root / relative).resolve()
            source.relative_to(self.root)
            if not source.is_file():
                raise RuntimeError(f"fonte Stable ausente: {relative}")
            destination = backup / "files" / relative
            atomic_write_bytes(destination, source.read_bytes(), attempts=12)
            records.append(
                {
                    "path": relative,
                    "sha256": sha256(source),
                    "backup_sha256": sha256(destination),
                }
            )
        manifest = self.root / "CODE_MANIFEST_V09114_R32.json"
        if not manifest.is_file():
            raise RuntimeError("manifesto Stable ausente")
        atomic_write_bytes(backup / "CODE_MANIFEST_V09114_R32.json", manifest.read_bytes(), attempts=12)
        payload = {
            "version": VERSION,
            "promotion_id": item.get("promotion_id"),
            "candidate_id": item.get("candidate_id"),
            "records": records,
            "manifest_sha256": sha256(manifest),
            "created_at": utc_now(),
        }
        atomic_write_json(backup / "BACKUP_MANIFEST.json", payload, indent=2, attempts=12)
        return backup, payload

    def _update_code_manifest(self, item: dict[str, Any]) -> None:
        path = self.root / "CODE_MANIFEST_V09114_R32.json"
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(value, dict) or not isinstance(value.get("files"), dict):
            raise RuntimeError("manifesto Stable invalido")
        release = dict(value.get("release") or {})
        if (
            str(value.get("version") or release.get("version")) != "1.0.1"
            or str(release.get("channel") or "").casefold() != "stable"
        ):
            raise RuntimeError("identidade publica divergente")
        for change in list((item.get("plan") or {}).get("changes") or []):
            relative = self._safe_source_path(str(change.get("path") or ""))
            value["files"][relative] = sha256(self.root / relative)
        history = list(value.get("evolution_promotion_r44_history") or [])[-49:]
        history.append(
            {
                "promotion_id": item.get("promotion_id"),
                "candidate_id": item.get("candidate_id"),
                "plan_sha256": item.get("plan_sha256"),
                "promoted_at": utc_now(),
                "human_approved": True,
                "automatic_promotion": False,
            }
        )
        value["evolution_promotion_r44_history"] = history
        atomic_write_json(path, value, indent=2, attempts=12)

    def _apply_source(self, item: dict[str, Any]) -> dict[str, Any]:
        changed: list[dict[str, Any]] = []
        for change in list((item.get("plan") or {}).get("changes") or []):
            relative = self._safe_source_path(str(change.get("path") or ""))
            stable = (self.root / relative).resolve()
            source = Path(str(change.get("candidate_source") or "")).resolve()
            stable.relative_to(self.root)
            if not stable.is_file() or sha256(stable) != str(change.get("before_sha256") or ""):
                raise RuntimeError(f"Stable mudou antes da promocao: {relative}")
            if not source.is_file() or sha256(source) != str(change.get("after_sha256") or ""):
                raise RuntimeError(f"candidata mudou antes da promocao: {relative}")
            atomic_write_bytes(stable, source.read_bytes(), attempts=15)
            if sha256(stable) != str(change.get("after_sha256") or ""):
                raise RuntimeError(f"hash promovido divergente: {relative}")
            changed.append(
                {
                    "path": relative,
                    "before_sha256": change.get("before_sha256"),
                    "promoted_sha256": sha256(stable),
                }
            )
        self._update_code_manifest(item)
        self._validate_promoted(changed)
        return {"changed": changed}

    def _validate_promoted(self, changed: list[dict[str, Any]]) -> None:
        for item in changed:
            relative = str(item.get("path") or "")
            source = (self.root / relative).read_text(encoding="utf-8")
            compile(source, relative, "exec")

    def _restore_backup(self, backup: Path, backup_manifest: dict[str, Any]) -> None:
        for record in reversed(list(backup_manifest.get("records") or [])):
            relative = self._safe_source_path(str(record.get("path") or ""))
            source = backup / "files" / relative
            if not source.is_file() or sha256(source) != str(record.get("backup_sha256") or ""):
                raise RuntimeError(f"backup divergente: {relative}")
            atomic_write_bytes(self.root / relative, source.read_bytes(), attempts=15)
            if sha256(self.root / relative) != str(record.get("sha256") or ""):
                raise RuntimeError(f"restauracao divergente: {relative}")
        manifest = backup / "CODE_MANIFEST_V09114_R32.json"
        if not manifest.is_file():
            raise RuntimeError("manifesto de backup ausente")
        atomic_write_bytes(
            self.root / "CODE_MANIFEST_V09114_R32.json", manifest.read_bytes(), attempts=15
        )

    def promote(self, promotion_id: str) -> dict[str, Any]:
        item = self.get(promotion_id)
        if not item:
            raise KeyError(promotion_id)
        if str(item.get("status") or "") != "approved":
            raise RuntimeError("promocao exige aprovacao humana anterior")
        if str(item.get("kind") or "") != "source_shadow":
            raise RuntimeError("configuracao sem mapeamento de consumidor nao pode ser aplicada")
        self._validate_current_plan(item)
        backup, backup_manifest = self._backup(item)
        try:
            result = self._apply_source(item)
        except Exception as exc:
            self._restore_backup(backup, backup_manifest)
            self._update(
                promotion_id,
                status="promotion_failed_rolled_back",
                result={
                    "error_type": type(exc).__name__,
                    "error": _clean(exc),
                    "rollback": "executed",
                    "backup": str(backup),
                    "stable_mutation_preserved": False,
                },
            )
            raise
        promoted = {
            **result,
            "backup": str(backup),
            "backup_manifest_sha256": sha256(backup / "BACKUP_MANIFEST.json"),
            "promoted_at": utc_now(),
            "human_approved": True,
            "automatic_promotion": False,
            "network_used": False,
        }
        return self._update(promotion_id, status="promoted", result=promoted)

    def restore(self, promotion_id: str) -> dict[str, Any]:
        item = self.get(promotion_id)
        if not item or str(item.get("status") or "") != "promoted":
            raise RuntimeError("somente uma promocao aplicada pode ser restaurada")
        result = dict(item.get("result") or {})
        for change in list(result.get("changed") or []):
            relative = self._safe_source_path(str(change.get("path") or ""))
            if sha256(self.root / relative) != str(change.get("promoted_sha256") or ""):
                raise RuntimeError(f"restauracao bloqueada; arquivo mudou depois: {relative}")
        backup = Path(str(result.get("backup") or "")).resolve()
        expected_root = self.root / "backups" / "stable_101_evolution_promotion_r44"
        try:
            backup.relative_to(expected_root.resolve())
        except ValueError as exc:
            raise RuntimeError("backup fora da area R4.4") from exc
        backup_manifest = json.loads(
            (backup / "BACKUP_MANIFEST.json").read_text(encoding="utf-8-sig")
        )
        self._restore_backup(backup, backup_manifest)
        return self._update(
            promotion_id,
            status="restored",
            result={**result, "restored_at": utc_now(), "rollback": "human_requested"},
        )

    def summary(self, limit: int = 200) -> dict[str, Any]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM evolution_promotions ORDER BY updated_at DESC LIMIT ?",
                (max(1, min(500, int(limit))),),
            ).fetchall()
            counts = connection.execute(
                "SELECT status, COUNT(*) AS total FROM evolution_promotions GROUP BY status"
            ).fetchall()
        return {
            "version": VERSION,
            "policy": asdict(self.policy()),
            "counts": {str(row["status"]): int(row["total"]) for row in counts},
            "promotions": [self._row(row) for row in rows],
            "updated_at": utc_now(),
            "human_approval_required": True,
            "automatic_promotion": False,
            "network_during_promotion": False,
        }
