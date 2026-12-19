
from __future__ import annotations
import os, shutil
from pathlib import Path

VERSION = "A1.13.12.10.13A.4.1.8-browser-intelligence-global-authority-1"

class ChromeDevtoolsAuthority:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.base = self.root / "tools" / "chrome_devtools_mcp"
        self.logs = self.root / "data" / "diagnostics" / "browser_intelligence"
        self.base.mkdir(parents=True, exist_ok=True)
        self.logs.mkdir(parents=True, exist_ok=True)

    def command(self):
        npx = shutil.which("npx")
        if not npx:
            raise RuntimeError("NPX_NOT_FOUND")
        return [
            npx, "-y", "chrome-devtools-mcp@latest",
            "--headless=true",
            "--isolated=true",
            "--page-id-routing=true",
            "--no-usage-statistics",
            "--no-performance-crux",
            "--redact-network-headers=true",
            "--javascript-evaluation=true",
            f"--log-file={self.logs / 'chrome_devtools_mcp.log'}",
        ]

    def env(self):
        env = os.environ.copy()
        env["CHROME_DEVTOOLS_MCP_NO_USAGE_STATISTICS"] = "1"
        env["CHROME_DEVTOOLS_MCP_NO_UPDATE_CHECKS"] = "1"
        env["CI"] = "1"
        env["NOVELFINDER_BROWSER_INTELLIGENCE"] = "1"
        return env

    def capability_manifest(self):
        return {
            "version": VERSION,
            "scope": "novelfinder_global",
            "browser_profile": "isolated_novelfinder_profile",
            "available_to_all_subsystems": True,
            "capabilities": {
                "navigation": True,
                "click": True,
                "fill": True,
                "fill_form": True,
                "type_text": True,
                "upload_file": True,
                "dialogs": True,
                "screenshots": True,
                "snapshots": True,
                "console": True,
                "network": True,
                "javascript_evaluation": True,
                "performance_traces": True,
                "lighthouse": True,
                "emulation": True,
            },
            "automatic_paid": False,
            "automatic_purchase": False,
            "automatic_external_publication": False,
            "credential_exfiltration": False,
            "personal_chrome_profile_access": False,
        }
