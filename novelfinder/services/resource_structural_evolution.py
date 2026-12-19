from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import json
import os
import random
import sqlite3
import time
import uuid

from novelfinder.services.resource_decision_engine import (
    GENOME_DEFAULTS,
    ResourceDecisionEngine,
    normalize_genome,
)
from novelfinder.services.resource_strategy_engine import (
    MODE as STRATEGY_MODE,
    STRUCTURE_DEFAULTS,
    STRUCTURE_OPTIONS,
    normalize_strategy,
    strategy_distance,
    strategy_fingerprint,
)


VERSION = "1.0.1-resource-structural-evolution-r1.8"
MODE = "shadow_structural_strategy_evolution"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, float(value)))


class ResourceStructuralEvolutionChamber:
    """Evolves the topology of resource decisions without rewriting Stable code.

    A strategy is a categorical algorithm topology interpreted by the Stable
    strategy engine. Mutants change aggregation, exploration, failure decay,
    reliability, evidence treatment, confidence and selection. Every candidate
    runs in shadow. Only a candidate with better fitness can become active.
    """

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root).resolve()
        self.base = self.root / "data" / "free_resource_hunter"
        self.base.mkdir(parents=True, exist_ok=True)
        self.database_path = self.base / "resource_structural_evolution.sqlite"
        self.policy_database_path = policy_dynamic_value('dyn_b5304eccd45b294145fc93a6', self.base / "resource_evolution.sqlite")
        self.engine = ResourceDecisionEngine(self.root)
        self._initialize()
        self._bootstrap()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=30.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=30000")
        return connection

    @contextmanager
    def _connection(self):
        connection = self._connect()
        try:
            yield connection
            connection.commit()
        except Exception:
            try:
                connection.rollback()
            except Exception:
                pass
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS structural_strategies(
                    strategy_id TEXT PRIMARY KEY,
                    generation INTEGER NOT NULL,
                    parent_id TEXT,
                    fingerprint TEXT NOT NULL,
                    strategy_json TEXT NOT NULL,
                    mutations_json TEXT NOT NULL DEFAULT '[]',
                    fitness REAL NOT NULL DEFAULT 0,
                    synthetic_fitness REAL NOT NULL DEFAULT 0,
                    real_fitness REAL NOT NULL DEFAULT 0,
                    evidence_count INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    promoted_at TEXT
                );

                CREATE TABLE IF NOT EXISTS structural_runs(
                    run_id TEXT PRIMARY KEY,
                    generation INTEGER NOT NULL,
                    parent_id TEXT NOT NULL,
                    parent_fitness REAL NOT NULL,
                    best_candidate_id TEXT,
                    best_fitness REAL NOT NULL,
                    promoted INTEGER NOT NULL DEFAULT 0,
                    population INTEGER NOT NULL,
                    evidence_count INTEGER NOT NULL DEFAULT 0,
                    detail_json TEXT NOT NULL DEFAULT '{}',
                    started_at TEXT NOT NULL,
                    finished_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_structural_strategy_status
                ON structural_strategies(status,generation DESC);

                CREATE INDEX IF NOT EXISTS idx_structural_strategy_generation
                ON structural_strategies(generation DESC,fitness DESC);
                """
            )

    def _active_genome(self) -> dict[str, float]:
        if not self.policy_database_path.is_file():
            return normalize_genome(GENOME_DEFAULTS)
        connection = sqlite3.connect(self.policy_database_path, timeout=30.0)
        try:
            connection.row_factory = sqlite3.Row
            row = connection.execute(
                "SELECT genome_json FROM evolution_genomes WHERE status='active' ORDER BY generation DESC LIMIT 1"
            ).fetchone()
        except sqlite3.DatabaseError:
            row = None
        finally:
            connection.close()
        if row is None:
            return normalize_genome(GENOME_DEFAULTS)
        try:
            value = json.loads(str(row["genome_json"] or "{}"))
        except Exception:
            value = {}
        return normalize_genome(value)

    def _bootstrap(self) -> None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT strategy_id FROM structural_strategies WHERE status='active' LIMIT 1"
            ).fetchone()
            if row:
                return
        strategy = normalize_strategy(STRUCTURE_DEFAULTS)
        fitness = self._fitness(strategy)
        strategy_id = "s0000_" + strategy_fingerprint(strategy)[:10]
        with self._connection() as connection:
            connection.execute(
                """
                INSERT OR REPLACE INTO structural_strategies(
                    strategy_id,generation,parent_id,fingerprint,strategy_json,
                    mutations_json,fitness,synthetic_fitness,real_fitness,
                    evidence_count,status,created_at,promoted_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    strategy_id,0,None,strategy_fingerprint(strategy),
                    json.dumps(strategy,sort_keys=True),"[]",
                    float(fitness["fitness"]),float(fitness["synthetic_fitness"]),
                    float(fitness["real_fitness"]),int(fitness["evidence_count"]),
                    "active",utc_now(),utc_now(),
                ),
            )

    def _row(self, row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        value = dict(row)
        try:
            strategy = json.loads(str(value.get("strategy_json") or "{}"))
        except Exception:
            strategy = {}
        try:
            mutations = json.loads(str(value.get("mutations_json") or "[]"))
        except Exception:
            mutations = []
        value["strategy"] = normalize_strategy(strategy)
        value["mutations"] = mutations if isinstance(mutations, list) else []
        value["strategy_mode"] = STRATEGY_MODE
        value["source_code_self_modification"] = False
        return value

    def active(self) -> dict[str, Any]:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM structural_strategies WHERE status='active' ORDER BY generation DESC LIMIT 1"
            ).fetchone()
        if row is None:
            self._bootstrap()
            return self.active()
        return self._row(row)

    def active_strategy(self) -> dict[str, str]:
        return dict(self.active()["strategy"])

    def lineage(self, *, limit: int = 1) -> list[dict[str, Any]]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM structural_strategies
                WHERE status IN ('active','ancestor')
                ORDER BY generation DESC,created_at DESC LIMIT ?
                """,
                (max(1,min(200,int(limit))),),
            ).fetchall()
        return [self._row(row) for row in rows]

    def _mutate(
        self,
        parent: dict[str, Any],
        rng: random.Random,
        *,
        intensity: float,
    ) -> tuple[dict[str, str], list[dict[str, Any]]]:
        child = normalize_strategy(parent)
        intensity = _clamp(float(intensity),0.05,1.0)
        keys = list(STRUCTURE_OPTIONS)
        rng.shuffle(keys)
        change_count = max(1,min(4,int(round(1 + intensity * 3))))
        selected = keys[:change_count]
        mutations: list[dict[str, Any]] = []
        for key in selected:
            before = child[key]
            options = [item for item in STRUCTURE_OPTIONS[key] if item != before]
            if not options:
                continue
            after = rng.choice(options)
            child[key] = after
            mutations.append({"component":key,"before":before,"after":after})
        return normalize_strategy(child),mutations

    def _synthetic_fitness(self, strategy: dict[str, Any]) -> dict[str, Any]:
        structure = normalize_strategy(strategy)
        genome = self._active_genome()
        now = utc_now()
        old = datetime.fromtimestamp(time.time()-14*86400,timezone.utc).isoformat(timespec="seconds")

        def resource(resource_id: str, **updates: Any) -> dict[str, Any]:
            row = {
                "resource_id":resource_id,"name":resource_id,"provider":resource_id,
                "domain":resource_id+".ai","category":"llm","free_type":"free_tier",
                "commercial_use":"allowed","api_available":1,"registration_required":0,
                "local_capable":0,"open_source":0,"verification_status":"verified",
                "signup_state":"available","score":50.0,"last_verified_at":now,
                "last_used_at":None,"use_count":0,"active":1,"notes":"",
            }
            row.update(updates)
            return row

        caps = policy_site_value('legacy.novelfinder.services.resource_structural_evolution.caps.L256', 'site_67973918c1102d8fd65b59ad', expected_type=tuple)
        def score(r: dict[str,Any], *, failures=None, recipe=None, capabilities=None) -> dict[str,Any]:
            return self.engine._score_one(
                r,None,list(capabilities or []),list(failures or []),dict(recipe or {}),
                failure_half_life_hours=24.0,exploration_weight=1.0,
                genome=genome,strategy=structure,
            )

        verified = score(resource("verified"),capabilities=caps)
        unverified = score(resource("unverified",verification_status="unverified"))
        success = score(resource("success"),recipe={"success_count":8,"failure_count":1})
        failed = score(resource("failed"),recipe={"success_count":1,"failure_count":8})
        fresh = score(resource("fresh",use_count=0))
        used = score(resource("used",use_count=100))
        recent_failure = score(resource("providerx",provider="ProviderX",domain="providerx.ai"),failures=[{
            "provider":"ProviderX","stage":"signup","error_type":"HTTPError",
            "occurrence_count":6,"status":"investigating","recovered_count":0,
            "last_seen_at":now,"last_recovered_at":None,
        }])
        old_failure = score(resource("providery",provider="ProviderY",domain="providery.ai"),failures=[{
            "provider":"ProviderY","stage":"signup","error_type":"HTTPError",
            "occurrence_count":6,"status":"investigating","recovered_count":0,
            "last_seen_at":old,"last_recovered_at":None,
        }])
        recovered = score(resource("providerz",provider="ProviderZ",domain="providerz.ai"),failures=[{
            "provider":"ProviderZ","stage":"signup","error_type":"HTTPError",
            "occurrence_count":4,"status":"recovered","recovered_count":4,
            "last_seen_at":old,"last_recovered_at":now,
        }])

        def margin(value: float,target: float,scale: float=3.0)->float:
            return _clamp(50.0+(value-target)*scale,0.0,100.0)

        metrics = {
            "verification":margin(verified["adaptive_score"]-unverified["adaptive_score"],10.0,2.0),
            "installer_reliability":margin(success["adaptive_score"]-failed["adaptive_score"],8.0,2.5),
            "exploration":margin(fresh["components"].get("exploration",0.0)-used["components"].get("exploration",0.0),3.0,6.0),
            "recent_failure_response":margin(50.0-recent_failure["adaptive_score"],-5.0,1.4),
            "failure_decay":margin(old_failure["adaptive_score"]-recent_failure["adaptive_score"],5.0,2.0),
            "recovery":margin(recovered["adaptive_score"]-old_failure["adaptive_score"],0.5,4.0),
            "confidence_separation":margin(verified["decision_confidence"]-unverified["decision_confidence"],0.08,150.0),
        }
        fitness = sum(metrics.values())/max(1,len(metrics))
        return {
            "fitness":round(fitness,6),
            "minimum_metric":round(min(metrics.values()),6),
            "metrics":{key:round(float(value),6) for key,value in metrics.items()},
        }

    def _real_fitness(self, strategy: dict[str,Any]) -> dict[str,Any]:
        structure = normalize_strategy(strategy)
        preview = self.engine.preview(
            maximum=200,failure_half_life_hours=24.0,exploration_weight=1.0,
            genome=self._active_genome(),strategy=structure,
            module_profile={"strength": 0.0},
        )
        rows = list(preview.get("top") or [])
        if not rows:
            return {"fitness":50.0,"evidence_count":0,"metrics":{"empty":50.0}}
        points: list[float] = []
        evidence_count=0
        installer_points=[]; failure_points=[]; verification_points=[]; exploration_points=[]
        for item in rows:
            score=float(item.get("adaptive_score") or 0.0)/100.0
            successes=int(item.get("installer_successes") or 0); failures=int(item.get("installer_failures") or 0)
            total=successes+failures
            if total:
                target=(successes+1.0)/(total+2.0)
                value=_clamp((1.0-abs(score-target))*100.0,0.0,100.0)
                installer_points.append(value); points.append(value); evidence_count+=min(5,total)
            if str(item.get("verification_status") or "")=="verified":
                value=_clamp(55.0+max(0.0,score-0.5)*70.0,0.0,100.0)
                verification_points.append(value); points.append(value); evidence_count+=1
            recent=int(item.get("recent_failure_cases") or 0)
            if recent:
                penalty=float(item.get("failure_penalty") or 0.0)
                value=_clamp(45.0+penalty*3.0,0.0,100.0)
                failure_points.append(value); points.append(value); evidence_count+=recent
            if int(item.get("use_count") or 0)==0:
                exploration=float((item.get("components") or {}).get("exploration") or 0.0)
                value=_clamp(45.0+exploration*6.0,0.0,100.0)
                exploration_points.append(value); points.append(value); evidence_count+=1
        preferred=list(preview.get("preferred") or [])
        categories={str(item.get("category") or "other") for item in preferred}
        diversity=50.0 if not preferred else _clamp(40.0+(len(categories)/len(preferred))*60.0,0.0,100.0)
        points.append(diversity)
        metrics={
            "installer":sum(installer_points)/len(installer_points) if installer_points else 50.0,
            "failures":sum(failure_points)/len(failure_points) if failure_points else 50.0,
            "verification":sum(verification_points)/len(verification_points) if verification_points else 50.0,
            "exploration":sum(exploration_points)/len(exploration_points) if exploration_points else 50.0,
            "diversity":diversity,
        }
        return {"fitness":round(sum(points)/max(1,len(points)),6),"evidence_count":int(evidence_count),"metrics":{k:round(float(v),6) for k,v in metrics.items()}}

    def _fitness(self,strategy: dict[str,Any]) -> dict[str,Any]:
        structure=normalize_strategy(strategy)
        synthetic=self._synthetic_fitness(structure)
        real=self._real_fitness(structure)
        evidence=int(real["evidence_count"])
        real_weight=0.45 if evidence>=8 else (0.25 if evidence>=3 else 0.10)
        synthetic_weight=1.0-real_weight
        distance=strategy_distance(structure,STRUCTURE_DEFAULTS)
        topology_cost=min(2.5,distance*2.5)
        total=synthetic_weight*float(synthetic["fitness"])+real_weight*float(real["fitness"])-topology_cost
        return {
            "fitness":round(total,6),"synthetic_fitness":float(synthetic["fitness"]),
            "synthetic_minimum_metric":float(synthetic["minimum_metric"]),
            "synthetic_metrics":synthetic["metrics"],"real_fitness":float(real["fitness"]),
            "real_metrics":real["metrics"],"evidence_count":evidence,"real_weight":real_weight,
            "topology_cost":round(topology_cost,6),
        }

    def evolve(
        self,*,population:int=12,mutation_intensity:float=0.34,
        minimum_gain:float=0.10,seed:int|None=None,
    )->dict[str,Any]:
        started=utc_now(); parent_row=self.active(); parent=normalize_strategy(parent_row["strategy"])
        generation=int(parent_row.get("generation") or 0)+1
        population=max(4,min(50,int(population))); mutation_intensity=_clamp(float(mutation_intensity),0.05,1.0)
        minimum_gain=_clamp(float(minimum_gain),0.0,20.0)
        rng=random.Random(seed if seed is not None else int(time.time_ns() ^ os.getpid()))
        parent_fitness=self._fitness(parent)
        candidates=[]; seen={strategy_fingerprint(parent)}
        for index in range(population):
            for _attempt in range(20):
                child,mutations=self._mutate(parent,rng,intensity=mutation_intensity)
                fingerprint=strategy_fingerprint(child)
                if fingerprint not in seen and mutations:
                    seen.add(fingerprint); break
            else: continue
            fitness=self._fitness(child)
            candidate_id=f"s{generation:04d}_{fingerprint[:10]}_{index:02d}"
            candidates.append({"strategy_id":candidate_id,"generation":generation,"parent_id":parent_row["strategy_id"],"fingerprint":fingerprint,"strategy":child,"mutations":mutations,**fitness})
        candidates.sort(key=lambda item:(float(item["fitness"]),float(item["synthetic_minimum_metric"])),reverse=True)
        best=candidates[0] if candidates else None
        promoted=bool(best and float(best["fitness"])>=float(parent_fitness["fitness"])+minimum_gain and float(best["synthetic_minimum_metric"])>=35.0)
        run_id=uuid.uuid4().hex; now=utc_now()
        with self._connection() as connection:
            for candidate in candidates:
                connection.execute(
                    """
                    INSERT OR REPLACE INTO structural_strategies(
                        strategy_id,generation,parent_id,fingerprint,strategy_json,
                        mutations_json,fitness,synthetic_fitness,real_fitness,
                        evidence_count,status,created_at,promoted_at
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        candidate["strategy_id"],generation,candidate["parent_id"],candidate["fingerprint"],
                        json.dumps(candidate["strategy"],sort_keys=True),json.dumps(candidate["mutations"],sort_keys=True),
                        float(candidate["fitness"]),float(candidate["synthetic_fitness"]),float(candidate["real_fitness"]),
                        int(candidate["evidence_count"]),"active" if promoted and candidate is best else "shadow",now,now if promoted and candidate is best else None,
                    ),
                )
            if promoted and best:
                connection.execute("UPDATE structural_strategies SET status='ancestor' WHERE strategy_id=?",(str(parent_row["strategy_id"]),))
                connection.execute("UPDATE structural_strategies SET status='shadow' WHERE generation=? AND strategy_id<>? AND status='active'",(generation,str(best["strategy_id"])))
            detail={
                "mode":MODE,"strategy_mode":STRATEGY_MODE,"minimum_gain":minimum_gain,
                "mutation_intensity":mutation_intensity,"source_code_self_modification":False,
                "candidate_fitness":[{"strategy_id":c["strategy_id"],"fitness":c["fitness"]} for c in candidates[:12]],
            }
            connection.execute(
                """
                INSERT INTO structural_runs(
                    run_id,generation,parent_id,parent_fitness,best_candidate_id,
                    best_fitness,promoted,population,evidence_count,detail_json,
                    started_at,finished_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (run_id,generation,str(parent_row["strategy_id"]),float(parent_fitness["fitness"]),str(best["strategy_id"]) if best else None,float(best["fitness"]) if best else float(parent_fitness["fitness"]),int(promoted),population,int((best or parent_fitness).get("evidence_count") or 0),json.dumps(detail,sort_keys=True),started,now),
            )
        active=self.active()
        return {
            "version":VERSION,"mode":MODE,"state":"promoted" if promoted else "shadow_complete",
            "generation":generation,"parent_id":parent_row["strategy_id"],"parent_fitness":float(parent_fitness["fitness"]),
            "best_candidate_id":best["strategy_id"] if best else None,"best_fitness":float(best["fitness"]) if best else float(parent_fitness["fitness"]),
            "fitness_gain":round((float(best["fitness"]) if best else float(parent_fitness["fitness"]))-float(parent_fitness["fitness"]),6),
            "promoted":promoted,"active_strategy_id":active["strategy_id"],"active_generation":int(active["generation"]),
            "active_strategy":active["strategy"],"mutations":list(best.get("mutations") or []) if best else [],
            "population":len(candidates),"evidence_count":int((best or parent_fitness).get("evidence_count") or 0),
            "candidate_testing":"shadow","structural_mutation":True,"source_code_self_modification":False,
            "static_failure_rules_added":False,"revisable":True,
        }

    def rollback_to_parent(self)->dict[str,Any]:
        active=self.active(); parent_id=str(active.get("parent_id") or "")
        if not parent_id:
            return {"state":"root_generation","active_strategy_id":active["strategy_id"]}
        with self._connection() as connection:
            parent=connection.execute("SELECT * FROM structural_strategies WHERE strategy_id=?",(parent_id,)).fetchone()
            if parent is None:
                return {"state":"parent_missing","active_strategy_id":active["strategy_id"]}
            connection.execute("UPDATE structural_strategies SET status='shadow' WHERE strategy_id=?",(str(active["strategy_id"]),))
            connection.execute("UPDATE structural_strategies SET status='active',promoted_at=? WHERE strategy_id=?",(utc_now(),parent_id))
        restored=self.active()
        return {"state":"rolled_back","active_strategy_id":restored["strategy_id"],"active_generation":int(restored["generation"]),"source_code_self_modification":False}

    def summary(self,*,limit:int=1)->dict[str,Any]:
        active=self.active()
        with self._connection() as connection:
            runs=connection.execute("SELECT * FROM structural_runs ORDER BY finished_at DESC LIMIT ?",(max(1,min(100,int(limit))),)).fetchall()
            mutation_count=connection.execute("SELECT COUNT(*) FROM structural_strategies WHERE status='ancestor'").fetchone()[0]
        items=[]
        for row in runs:
            item=dict(row)
            try: item["detail"]=json.loads(item.pop("detail_json") or "{}")
            except Exception: item["detail"]={}
            item["promoted"]=bool(item.get("promoted")); items.append(item)
        return {
            "version":VERSION,"mode":MODE,"strategy_mode":STRATEGY_MODE,
            "active_strategy_id":active["strategy_id"],"generation":int(active["generation"]),
            "fitness":float(active["fitness"]),"synthetic_fitness":float(active["synthetic_fitness"]),
            "real_fitness":float(active["real_fitness"]),"evidence_count":int(active["evidence_count"]),
            "strategy":active["strategy"],"last_mutations":active["mutations"],
            "promoted_structures":int(mutation_count),"lineage":self.lineage(limit=limit),"recent_runs":items,
            "candidate_testing":"shadow","selection":"fitness_against_active_structure",
            "structural_mutation":True,"source_code_self_modification":False,
            "static_failure_rules_added":False,"revisable":True,
        }


__all__=["ResourceStructuralEvolutionChamber","VERSION","MODE"]
