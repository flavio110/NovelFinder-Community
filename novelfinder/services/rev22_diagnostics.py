from __future__ import annotations
import json,time
from pathlib import Path
def report(root):
    root=Path(root)
    from novelfinder.services.cross_platform_publish import VERSION
    result={"version":"REV22","publisher_version":VERSION,"generated_at":time.time(),"connectors":["youtube","vimeo","tiktok_draft","tiktok_direct"]}
    out=root/"diagnostics/rev22_cross_publish.json"; out.parent.mkdir(parents=True,exist_ok=True)
    tmp=out.with_suffix(".tmp"); tmp.write_text(json.dumps(result,ensure_ascii=False,indent=2)+chr(10),encoding="utf-8")
    json.loads(tmp.read_text(encoding="utf-8")); tmp.replace(out); return result
