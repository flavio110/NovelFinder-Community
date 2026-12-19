from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
import json, os, shutil, subprocess
from pathlib import Path

VERSION='A1.13.12.10.13A.4.2.0-browser-runtime-unified-1'

POSITIONAL_PAGE_TOOLS={
    'take_snapshot','take_screenshot','list_console_messages','get_console_message',
    'list_network_requests','get_network_request','click','hover','fill','fill_form',
    'type_text','press_key','wait_for','handle_dialog','emulate','resize_page',
    'navigate_page','close_page','lighthouse_audit','performance_start_trace',
    'performance_stop_trace','performance_analyze_insight'
}
PAGE_OPTION_TOOLS={'evaluate_script'}

class UnifiedChromeRuntime:
    def __init__(self,root:Path):
        self.root=Path(root).resolve()
        self.cli=self._resolve_cli()
        self._help_cache={}

    def _resolve_cli(self)->Path:
        direct=shutil.which('chrome-devtools')
        if direct:
            return Path(direct)
        npm=shutil.which('npm')
        if not npm:
            raise RuntimeError('NPM_NOT_FOUND')
        p=subprocess.run([npm,'prefix','-g'],capture_output=True,text=True,
                         encoding='utf-8',errors='replace',timeout=30)
        if p.returncode:
            raise RuntimeError('NPM_PREFIX_FAILED')
        prefix=Path((p.stdout or '').strip())
        candidates=[
            prefix/'chrome-devtools.cmd',
            prefix/'chrome-devtools',
            prefix/'bin'/'chrome-devtools.cmd',
            prefix/'bin'/'chrome-devtools'
        ]
        for c in candidates:
            if c.is_file():
                return c
        js=prefix/'node_modules'/'chrome-devtools-mcp'/'build'/'src'/'bin'/'chrome-devtools.js'
        if js.is_file():
            return js
        raise RuntimeError('CHROME_DEVTOOLS_CLI_NOT_FOUND')

    def _env(self):
        e=os.environ.copy()
        e['CHROME_DEVTOOLS_MCP_NO_USAGE_STATISTICS']='1'
        e['CHROME_DEVTOOLS_MCP_NO_UPDATE_CHECKS']='1'
        e['PYTHONIOENCODING']='utf-8'
        e['PYTHONUTF8']='1'
        e['CI']='1'
        return e

    def _base(self):
        if self.cli.suffix.lower()=='.js':
            node=shutil.which('node')
            if not node:
                raise RuntimeError('NODE_NOT_FOUND')
            return [node,str(self.cli)]
        return [str(self.cli)]

    def _run(self,args,timeout=2.0):
        return subprocess.run(
            [*self._base(),*map(str,args)],
            cwd=str(self.root),
            env=self._env(),
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
            timeout=timeout
        )

    def help(self,tool:str)->str:
        if tool not in self._help_cache:
            p=self._run([tool,'--help'],timeout=30)
            self._help_cache[tool]=(p.stdout or '')+'\n'+(p.stderr or '')
        return self._help_cache[tool]

    def list_pages(self):
        p=self._run(['list_pages','--output-format=json'],timeout=60)
        obj={}
        try:
            obj=json.loads((p.stdout or '').strip() or '{}')
        except Exception:
            pass
        return {'returncode':p.returncode,'stdout':p.stdout or '',
                'stderr':p.stderr or '','json':obj}

    def selected_page_id(self)->int:
        r=self.list_pages()
        pages=(r.get('json') or {}).get('pages') or []
        if not pages:
            raise RuntimeError('NO_BROWSER_PAGE')
        selected=next((x for x in pages if x.get('selected')),None) or pages[0]
        return int(selected['id'])

    def call(self,tool:str,*args:str,timeout=2.0,json_output=True):
        args=[str(x) for x in args]
        injected=None
        if tool in POSITIONAL_PAGE_TOOLS:
            if not args or not args[0].isdigit():
                injected=self.selected_page_id()
                args.insert(0,str(injected))
        elif tool in PAGE_OPTION_TOOLS:
            if '--pageId' not in args and '--page-id' not in args:
                injected=self.selected_page_id()
                args.extend(['--pageId',str(injected)])

        cmd=[tool,*args]
        if json_output and '--output-format=json' not in cmd:
            cmd.append('--output-format=json')
        p=self._run(cmd,timeout=timeout)
        stdout=p.stdout or ''
        stderr=p.stderr or ''
        obj=None
        if json_output and stdout.strip():
            try:
                obj=json.loads(stdout)
            except Exception:
                pass
        return {
            'tool':tool,'args':args,'returncode':p.returncode,
            'stdout':stdout,'stderr':stderr,'json':obj,
            'injected_page_id':injected,'cli':str(self.cli)
        }

    def navigate(self,url:str):
        return self.call('navigate_page','--url',url,'--timeout','15000',timeout=45)

    def evaluate(self,function_source:str,timeout=2.0):
        return self.call('evaluate_script',function_source,timeout=timeout)

    def json_value(self,obj):
        if isinstance(obj,dict):
            for key in ('value','result','data','json'):
                if key in obj:
                    v=obj[key]
                    if isinstance(v,str):
                        try:
                            return json.loads(v)
                        except Exception:
                            pass
                    if isinstance(v,(list,dict)):
                        return v
            for v in obj.values():
                got=self.json_value(v)
                if got is not None:
                    return got
        elif isinstance(obj,list):
            return obj
        elif isinstance(obj,str):
            try:
                return json.loads(obj)
            except Exception:
                return None
        return None


# BEGIN NOVELFINDER A1.13.14.3.2 COMPUTER USE BINDING
try:
    from novelfinder.services.computer_use_authority_a1131432 import (
        broker_capability as computer_use_broker_capability_a1131432,
        execute as computer_use_execute_a1131432,
        status as computer_use_status_a1131432,
        supervisor_capability as computer_use_supervisor_capability_a1131432,
    )
    COMPUTER_USE_A1131432_AVAILABLE = True
except Exception:
    COMPUTER_USE_A1131432_AVAILABLE = False

    def computer_use_status_a1131432():
        return {
            "version": "A1.13.14.3.2",
            "ready": False,
        }

    def computer_use_execute_a1131432(request):
        raise RuntimeError(
            "A1.13.14.3.2 Computer Use authority unavailable"
        )

    def computer_use_broker_capability_a1131432():
        return {
            "kind": "computer_use",
            "available": False,
        }

    def computer_use_supervisor_capability_a1131432():
        return {
            "capability": "computer_use",
            "ready": False,
        }
# END NOVELFINDER A1.13.14.3.2 COMPUTER USE BINDING
