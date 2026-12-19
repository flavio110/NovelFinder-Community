
from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
import json, os, shutil, subprocess
from pathlib import Path
from typing import Any

VERSION="A1.13.12.10.13A.4.1.8.5.1-browser-intelligence-cli-broker-utf8-1"

PAGE_SCOPED_TOOLS={
    "take_snapshot","take_screenshot","list_console_messages","get_console_message",
    "list_network_requests","get_network_request","click","hover","fill","fill_form",
    "type_text","press_key","wait_for","handle_dialog","evaluate_script","emulate",
    "resize_page","navigate_page","close_page","lighthouse_audit",
    "performance_start_trace","performance_stop_trace","performance_analyze_insight"
}

class BrowserIntelligenceBroker:
    def __init__(self, root: Path):
        self.root=Path(root).resolve()
        from novelfinder.services.chrome_devtools_cli_resolver_a113 import resolve_chrome_devtools_cli
        self.cli_path=resolve_chrome_devtools_cli()

    def _env(self):
        e=os.environ.copy()
        e["CHROME_DEVTOOLS_MCP_NO_USAGE_STATISTICS"]="1"
        e["CHROME_DEVTOOLS_MCP_NO_UPDATE_CHECKS"]="1"
        e["CI"]="1"
        e["PYTHONIOENCODING"]="utf-8"
        e["PYTHONUTF8"]="1"
        return e

    def _base(self):
        if self.cli_path.suffix.lower()==".js":
            node=shutil.which("node")
            if not node:
                raise RuntimeError("NODE_NOT_FOUND_FOR_CHROME_DEVTOOLS_JS")
            return [node,str(self.cli_path)]
        return [str(self.cli_path)]

    def _run(self,args,timeout=2.0):
        # chrome-devtools emits Unicode/emoji diagnostics. Windows' inherited
        # CP1252 decoder can crash subprocess reader threads, so always decode
        # explicitly as UTF-8 and replace malformed bytes instead of losing stdout.
        return subprocess.run(
            [*self._base(),*map(str,args)],
            cwd=str(self.root),
            env=self._env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout
        )

    @staticmethod
    def _stdout(p):
        return p.stdout if isinstance(p.stdout,str) else ""

    @staticmethod
    def _stderr(p):
        return p.stderr if isinstance(p.stderr,str) else ""

    def list_pages(self,timeout=2.0):
        p=self._run(["list_pages","--output-format=json"],timeout=timeout)
        stdout=self._stdout(p)
        stderr=self._stderr(p)
        obj=None
        if stdout.strip():
            try: obj=json.loads(stdout)
            except Exception: pass
        return {"returncode":p.returncode,"stdout":stdout,"stderr":stderr,"json":obj}

    def selected_page_id(self)->int:
        r=self.list_pages()
        if r["returncode"]!=0:
            raise RuntimeError("LIST_PAGES_FAILED_FOR_PAGE_CONTEXT")
        obj=r.get("json") or {}
        pages=obj.get("pages") or []
        if not pages:
            raise RuntimeError("NO_BROWSER_PAGE_AVAILABLE")
        selected=next((x for x in pages if x.get("selected")),None) or pages[0]
        return int(selected["id"])

    def call(self, tool: str, *args: str, timeout: int=2, json_output: bool=True,
             auto_page_context: bool=False)->dict[str,Any]:
        final_args=[str(x) for x in args]
        injected_page_id=None
        if auto_page_context and tool in PAGE_SCOPED_TOOLS:
            if not final_args or not str(final_args[0]).isdigit():
                injected_page_id=self.selected_page_id()
                final_args.insert(0,str(injected_page_id))
        cmd=[tool,*final_args]
        if json_output:
            cmd.append("--output-format=json")
        p=self._run(cmd,timeout=timeout)
        stdout=self._stdout(p)
        stderr=self._stderr(p)
        result={
            "tool":tool,
            "args":final_args,
            "returncode":p.returncode,
            "stdout":stdout,
            "stderr":stderr,
            "cli":str(self.cli_path),
            "injected_page_id":injected_page_id,
        }
        if json_output and stdout.strip():
            try: result["json"]=json.loads(stdout)
            except Exception: pass
        return result
