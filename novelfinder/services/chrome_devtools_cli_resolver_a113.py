
from __future__ import annotations
import os, shutil, subprocess
from pathlib import Path

def resolve_chrome_devtools_cli() -> Path:
    direct=shutil.which("chrome-devtools")
    if direct:
        return Path(direct)

    npm=shutil.which("npm")
    if not npm:
        raise RuntimeError("NPM_NOT_FOUND")

    p=subprocess.run([npm,"prefix","-g"],capture_output=True,text=True,timeout=30)
    if p.returncode:
        raise RuntimeError("NPM_GLOBAL_PREFIX_FAILED")
    prefix=Path(p.stdout.strip())

    candidates=[
        prefix/"chrome-devtools.cmd",
        prefix/"chrome-devtools",
        prefix/"bin"/"chrome-devtools.cmd",
        prefix/"bin"/"chrome-devtools",
    ]
    for c in candidates:
        if c.is_file():
            return c

    # Last-resort direct node entrypoint from the installed package.
    node=shutil.which("node")
    js=prefix/"node_modules"/"chrome-devtools-mcp"/"build"/"src"/"bin"/"chrome-devtools.js"
    if node and js.is_file():
        # Store marker file pointing to JS; caller handles node wrapper.
        return js

    raise RuntimeError("CHROME_DEVTOOLS_CLI_NOT_FOUND_IN_NPM_PREFIX")
