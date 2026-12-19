
from __future__ import annotations
VERSION="A1.13.12.10.13A.5.2.2-fixture-target-1"

def choose_entrypoint(name:str)->bool:
    n=(name or "").casefold()
    return any(token in n for token in ("mcp", "agent", "server", "client"))
