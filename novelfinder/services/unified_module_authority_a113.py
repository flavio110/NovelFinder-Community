from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from collections import Counter, defaultdict
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any
import ast
import json
import os
import time

VERSION = "A1.13.12.10.13A.6.0.0"


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def atomic_json(path: Path, value: Any):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    os.replace(temporary, path)


def append_jsonl(path: Path, value: Any):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str) + "\n")


def read_json(path: Path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else None
    except (OSError, ValueError):
        return None


def domain_for(relative: str):
    low = relative.casefold()
    rules = {
        "research": ("research", "search", "resource", "provider"),
        "translation": ("translat", "subtitle", "language"),
        "audio": ("audio", "tts", "voice", "dubbing", "whisper"),
        "video": ("video", "media", "scene", "youtube", "vimeo"),
        "learning": ("learn", "memory", "brain", "reason"),
        "autonomy": ("autonom", "supervisor", "completion", "worker", "orchestrat"),
        "interface": ("streamlit", "browser", "ui", "page", "launcher"),
        "infrastructure": ("runtime", "gateway", "cache", "database", "sqlite", "docker"),
        "security": ("security", "credential", "secret", "auth"),
    }
    scores = {name: sum(token in low for token in tokens) for name, tokens in rules.items()}
    winner, score = max(scores.items(), key=lambda item: item[1])
    return winner if score else "core"


class StaticModuleGraph:
    """Maps every Python module without importing it or triggering side effects."""
    def __init__(self, root: Path):
        self.root = Path(root).resolve()

    def _paths(self):
        for area in (self.root / "novelfinder", self.root / "devtools"):
            if not area.is_dir():
                continue
            for path in area.rglob("*.py"):
                low = {part.casefold() for part in path.parts}
                if "__pycache__" not in low and "backups" not in low and ".git" not in low:
                    yield path

    def build(self):
        modules = []
        module_names = {}
        for path in sorted(self._paths()):
            relative = path.relative_to(self.root).as_posix()
            name = relative[:-3].replace("/", ".")
            if name.endswith(".__init__"):
                name = name[:-9]
            module_names[name] = relative
            try:
                source = path.read_text(encoding="utf-8", errors="replace")
                tree = ast.parse(source, filename=relative)
                imports = []
                definitions = []
                entrypoint = False
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        imports.extend(alias.name for alias in node.names)
                    elif isinstance(node, ast.ImportFrom) and node.module:
                        imports.append(node.module)
                        imports.extend(node.module+"."+alias.name for alias in node.names if alias.name!="*")
                    elif isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                        definitions.append(node.name)
                    elif isinstance(node, ast.Compare) and any(
                        isinstance(part, ast.Constant) and part.value == "__main__" for part in ast.walk(node)
                    ):
                        entrypoint = True
                status = "PARSED"
                error = None
            except (OSError, SyntaxError) as exc:
                imports, definitions, entrypoint = [], [], False
                status, error = "UNPARSEABLE", type(exc).__name__ + ":" + str(exc)
            modules.append({
                "module": name, "path": relative, "domain": domain_for(relative),
                "status": status, "error": error, "imports": sorted(set(imports)),
                "definitions": sorted(set(definitions)), "entrypoint": entrypoint,
                "sha256": sha256(path.read_bytes()).hexdigest() if path.is_file() else None,
            })
        known = set(module_names)
        edges = []
        for row in modules:
            for imported in row["imports"]:
                matches = [name for name in known if imported == name or imported.startswith(name + ".")]
                if matches:
                    edges.append({"from": row["module"], "to": max(matches, key=len), "kind": "python_import"})
        return modules, edges


class RuntimeSurface:
    """Connects durable status/evidence surfaces to their inferred domains."""
    def __init__(self, root: Path):
        self.root = Path(root).resolve()

    def collect(self, limit=50):
        candidates = []
        data = self.root / "data"
        if data.is_dir():
            for index, path in enumerate(data.rglob("*.json")):
                if index >= limit:
                    break
                try:
                    stat = path.stat()
                except OSError:
                    continue
                relative = path.relative_to(self.root).as_posix()
                candidates.append({"path": relative, "domain": domain_for(relative), "mtime_ns": stat.st_mtime_ns, "size": stat.st_size})
        newest = {}
        for row in candidates:
            domain = row["domain"]
            if domain not in newest or row["mtime_ns"] > newest[domain]["mtime_ns"]:
                newest[domain] = row
        return {"files_seen": len(candidates), "newest_by_domain": newest}


class IncidentWorkBridge:
    """Links A5 incidents and dispatch requests once, without duplicate execution."""
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.a5 = self.root / "data" / "engineering_nervous_system"
        self.out = self.root / "data" / "work_control"
        self.state_path = self.out / "a6_incident_bridge_state.json"

    def reconcile(self):
        state = read_json(self.state_path) or {"linked": {}}
        linked = state.get("linked") if isinstance(state.get("linked"), dict) else {}
        requests = {}
        request_log = self.a5 / "codex_maintenance_requests.jsonl"
        if request_log.is_file():
            for line in request_log.read_text(encoding="utf-8", errors="replace").splitlines()[-5000:]:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and row.get("incident_id"):
                    requests[str(row["incident_id"])] = row
        latest_request = read_json(self.a5 / "codex_maintenance_request_latest.json")
        if latest_request and latest_request.get("incident_id"):
            requests[str(latest_request["incident_id"])] = latest_request
        new_links = 0
        incidents = self.a5 / "incidents"
        if incidents.is_dir():
            for path in sorted(incidents.glob("*.json")):
                incident = read_json(path)
                if not incident or not incident.get("incident_id"):
                    continue
                incident_id = str(incident["incident_id"])
                request = requests.get(incident_id, {})
                link = {
                    "work_id": incident_id, "source": "a5_engineering_nervous_system",
                    "domain": domain_for(" ".join(incident.get("target_files") or []) + " " + str(incident.get("operation"))),
                    "incident_path": path.relative_to(self.root).as_posix(),
                    "classification": incident.get("classification"),
                    "target_files": incident.get("target_files") or [],
                    "dispatch_status": request.get("dispatch_status", "PENDING_A5_DISPATCH"),
                    "authority": "AUTONOMOUS_REVERSIBLE", "updated_at": utcnow(),
                }
                semantic = {key:value for key,value in link.items() if key != "updated_at"}
                digest = sha256(json.dumps(semantic, sort_keys=True).encode()).hexdigest()
                previous = linked.get(incident_id, {})
                if previous.get("semantic") != digest:
                    append_jsonl(self.out / "a6_unified_work_queue.jsonl", link)
                    new_links += 1
                linked[incident_id] = {"semantic": digest, "link": link}
        state = {"version": VERSION, "updated_at": utcnow(), "linked": linked}
        atomic_json(self.state_path, state)
        return {"incidents_linked": len(linked), "new_or_changed_links": new_links,
                "dispatch_statuses": dict(Counter(x["link"]["dispatch_status"] for x in linked.values()))}


class UnifiedModuleAuthority:
    """A6: all modules -> graph -> runtime evidence -> incident/work authority."""
    def __init__(self, root: Path, minimum_interval=60.0):
        self.root = Path(root).resolve()
        self.minimum_interval = float(minimum_interval)
        self.out = self.root / "data" / "unified_module_authority"
        self.latest = self.out / "status_latest.json"

    def due(self):
        try:
            return time.time() - self.latest.stat().st_mtime >= self.minimum_interval
        except OSError:
            return True

    def run_cycle(self, force=False):
        if not force and not self.due():
            return {"version": VERSION, "status": "NOT_DUE"}
        modules, edges = StaticModuleGraph(self.root).build()
        runtime = RuntimeSurface(self.root).collect()
        bridge = IncidentWorkBridge(self.root).reconcile()
        domains = Counter(row["domain"] for row in modules)
        unparseable = [row["path"] for row in modules if row["status"] != "PARSED"]
        report = {
            "version": VERSION, "created_at": utcnow(),
            "status": "PASS" if not unparseable else "PASS_WITH_UNPARSEABLE_MODULES",
            "authority": {
                "local_reversible": "AUTONOMOUS_MAXIMUM", "technical_repair": "AUTONOMOUS_MAXIMUM",
                "optimization": "AUTONOMOUS_MAXIMUM", "tests_and_rollback": "MANDATORY",
                "paid_purchase": "HUMAN_GATE", "credential_export": "PROHIBITED",
                "external_publication": "HUMAN_GATE", "irreversible_deletion": "HUMAN_GATE",
            },
            "module_count": len(modules), "dependency_edge_count": len(edges),
            "entrypoint_count": sum(bool(row["entrypoint"]) for row in modules),
            "domains": dict(sorted(domains.items())), "unparseable": unparseable,
            "runtime": runtime, "incident_bridge": bridge,
        }
        graph = {"version": VERSION, "created_at": report["created_at"], "modules": modules, "edges": edges}
        atomic_json(self.out / "module_graph_latest.json", graph)
        atomic_json(self.latest, report)
        atomic_json(self.root / "data" / "work_control" / "a6_unified_authority_latest.json", report)
        return report
