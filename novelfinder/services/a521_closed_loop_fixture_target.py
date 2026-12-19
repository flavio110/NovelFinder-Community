
from __future__ import annotations
VERSION="A1.13.12.10.13A.5.2.1-fixture-target-1"

def candidate_entrypoint(name:str)->bool:
    # Deliberately broad fixture reproducing the class of bug seen in 4.3.5.
    n=(name or "").casefold()
    return any(token in n for token in ("mcp","agent","server"))
