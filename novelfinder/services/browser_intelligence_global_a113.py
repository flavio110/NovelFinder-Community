from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from pathlib import Path
from typing import Any

class BrowserIntelligence:
    def __init__(self,root:Path,caller:str):
        from novelfinder.services.browser_capability_router_a113 import GlobalBrowserCapabilityRouter
        self.router=GlobalBrowserCapabilityRouter(root)
        self.caller=caller
    def call(self,tool:str,*args:str,timeout:int=2)->dict[str,Any]:
        return self.router.route(self.caller,tool,*args,timeout=timeout)

def for_resource_intelligence(root): return BrowserIntelligence(root,"resource_intelligence")
def for_codex_solo(root): return BrowserIntelligence(root,"codex_solo")
def for_supervisor(root): return BrowserIntelligence(root,"supervisor")
def for_autopilot(root): return BrowserIntelligence(root,"autopilot")
def for_research(root): return BrowserIntelligence(root,"research")
def for_seo(root): return BrowserIntelligence(root,"seo")
def for_acquisition(root): return BrowserIntelligence(root,"acquisition")
def for_diagnostics(root): return BrowserIntelligence(root,"diagnostics")
def for_recovery(root): return BrowserIntelligence(root,"recovery")
def for_ui_qa(root): return BrowserIntelligence(root,"ui_qa")
def for_translation(root): return BrowserIntelligence(root,"translation")
def for_dubbing(root): return BrowserIntelligence(root,"dubbing")
def for_publishing(root): return BrowserIntelligence(root,"publishing")
