from __future__ import annotations
from pathlib import Path
from datetime import datetime, timezone
import json, shutil
from novelfinder.services.live_execution_watchdog_a113 import LiveExecutionWatchdog

VERSION = "A1.13.12.10.13A.4.3.6"

class FunctionalCapabilityProof:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        from novelfinder.services.global_capability_broker_a113 import GlobalCapabilityBroker
        self.broker = GlobalCapabilityBroker(self.root)
        self.diag = self.root / "data" / "diagnostics" / "functional_capability_proof"
        self.diag.mkdir(parents=True, exist_ok=True)
        self.watchdog = LiveExecutionWatchdog(self.root)

    def _provider(self, name):
        return next((x for x in self.broker.registry["providers"] if x["provider"] == name), None)

    def _python(self, row):
        if str(row.get("provider") or "").casefold() == "d4vinci/scrapling":
            sidecar = self.root / "sidecars" / "scrapling" / "venv" / "Scripts" / "python.exe"
            if sidecar.is_file():
                return sidecar
        path = Path(row.get("path") or "") / ".venv_novelfinder" / "Scripts" / "python.exe"
        return path if path.is_file() else None

    def _manifest_entrypoints(self, row):
        base = Path(row.get("path") or "")
        manifest = base / "package.json"
        if not manifest.is_file(): return []
        try: data = json.loads(manifest.read_text(encoding="utf-8"))
        except Exception: return []
        bins = data.get("bin") or {}
        if isinstance(bins, str): bins = {data.get("name", "package"): bins}
        return [["node", str((base / value).resolve()), "--help"] for value in bins.values()
                if isinstance(value, str) and (base / value).is_file()]

    def prove_node_or_mcp(self, provider, capability):
        row = self._provider(provider)
        if not row: return {"ok": False, "reason": "PROVIDER_MISSING", "provider": provider}
        commands = self._manifest_entrypoints(row)
        for ep in row.get("entrypoints", []):
            command = ep.get("command") if isinstance(ep, dict) else None
            if isinstance(command, list) and command: commands.append(command)
        if not commands: return {"ok": False, "reason": "MANIFEST_ENTRYPOINT_MISSING", "provider": provider}
        attempts = []
        for command in commands[:4]:
            result = self.watchdog.run(capability=capability, command=command, cwd=Path(row["path"]),
                                       timeout=30, target_file="novelfinder/services/functional_capability_proof_a113.py")
            attempts.append({"command": command, "result": result})
            if result["state"] == "PASS": return {"ok": True, "provider": provider, "proof": "MANIFEST_ENTRYPOINT", "attempts": attempts}
        return {"ok": False, "provider": provider, "proof": "MANIFEST_ENTRYPOINT", "attempts": attempts}

    def prove_scrapling(self):
        row = self._provider("D4Vinci/Scrapling")
        if not row: return {"ok": False, "reason": "PROVIDER_MISSING"}
        python = self._python(row)
        if not python: return {"ok": False, "reason": "QUARANTINE_PYTHON_MISSING"}
        code = """import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from scrapling.fetchers import Fetcher
class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *args): pass
    def do_GET(self):
        self.send_response(200); self.end_headers()
        self.wfile.write(b'<html><p id="proof">nf-static-fetch-proof</p></html>')
server=HTTPServer(('127.0.0.1',0),Fixture)
thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start()
try:
    page=Fetcher.get('http://127.0.0.1:'+str(server.server_port),timeout=5,retries=1,stealthy_headers=False)
    assert page.status == 200 and page.css('#proof::text').get() == 'nf-static-fetch-proof'
    print('SCRAPLING_HTTP_AND_EXTRACTION_VERIFIED')
finally:
    server.shutdown();server.server_close();thread.join(timeout=2)
"""
        result = self.watchdog.run(capability="WEB_ACQUIRE", command=[str(python), "-I", "-c", code],
                                   cwd=Path(row["path"]), timeout=90,
                                   target_file="novelfinder/services/functional_capability_proof_a113.py")
        return {"ok": result["state"] == "PASS", "provider": "D4Vinci/Scrapling", "proof": "ISOLATED_HTTP_AND_EXTRACTION", "result": result}

    def prove_browser(self):
        try:
            from novelfinder.services.browser_runtime_unified_a113 import UnifiedChromeRuntime
            result = UnifiedChromeRuntime(self.root).list_pages()
            return {"ok": result.get("returncode") == 0, "provider": "chrome-devtools", "proof": "LIST_PAGES",
                    "returncode": result.get("returncode"), "stdout_tail": (result.get("stdout") or "")[-4000:]}
        except Exception as exc:
            return {"ok": False, "provider": "chrome-devtools", "error": type(exc).__name__ + ":" + str(exc)}

    def prove_ollama(self):
        executable = shutil.which("ollama")
        if not executable: return {"ok": False, "provider": "ollama", "reason": "OLLAMA_CLI_NOT_FOUND"}
        result = self.watchdog.run(capability="LOCAL_REASONING", command=[executable, "list"], cwd=self.root,
                                   timeout=45, target_file="novelfinder/services/functional_capability_proof_a113.py")
        return {"ok": result["state"] == "PASS", "provider": "ollama", "proof": "OLLAMA_LIST", "result": result}

    def prove_code_repair(self):
        python = self.root / "venv" / "Scripts" / "python.exe"
        code = ("from pathlib import Path;"
                "from novelfinder.services.completion_solo_code_engine_a113 import CodexSoloCodeEngine;"
                "from novelfinder.services.completion_supervisor_a113 import Supervisor;"
                f"r=Path({str(self.root)!r});s=Supervisor(r);CodexSoloCodeEngine(r,s.store);print('CODEX_SOLO_IMPORT_OK')")
        result = self.watchdog.run(capability="CODE_REPAIR", command=[str(python), "-c", code], cwd=self.root,
                                   timeout=60, target_file="novelfinder/services/functional_capability_proof_a113.py")
        return {"ok": result["state"] == "PASS", "provider": "codex-solo", "proof": "IMPORT_CONSTRUCTION", "result": result}

    def run(self):
        proofs = [{"capability": "WEB_ACQUIRE", "result": self.prove_scrapling()},
                  {"capability": "CODE_MEMORY", "result": self.prove_node_or_mcp("DeusData/codebase-memory-mcp", "CODE_MEMORY")},
                  {"capability": "MCP_DISCOVERY", "result": self.prove_node_or_mcp("Agentled/mcp-server", "MCP_DISCOVERY")},
                  {"capability": "MCP_BRIDGE", "result": self.prove_node_or_mcp("HelpCode-ai/anythingmcp", "MCP_BRIDGE")},
                  {"capability": "BROWSER_CONTROL", "result": self.prove_browser()},
                  {"capability": "LOCAL_REASONING", "result": self.prove_ollama()},
                  {"capability": "CODE_REPAIR", "result": self.prove_code_repair()}]
        report = {"version": VERSION, "created_at": datetime.now(timezone.utc).isoformat(), "proofs": proofs,
                  "functional_pass": sum(x["result"].get("ok", False) for x in proofs), "functional_total": len(proofs)}
        report["all_functional"] = report["functional_pass"] == report["functional_total"]
        path = self.diag / "functional_capability_proof_latest.json"
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return report
