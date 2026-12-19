from __future__ import annotations
import json, time
from pathlib import Path

def report(root):
    root=Path(root)
    from novelfinder.services.multi_platform_source import supported_sources
    from novelfinder.services.monetization_hub import offers, MonetizationLedger
    ledger=MonetizationLedger(root/"data/business/monetization.sqlite")
    result={
        "version":"REV21",
        "generated_at":time.time(),
        "supported_sources":supported_sources(),
        "offer_count":len(offers()),
        "business_summary":ledger.summary(),
    }
    out=root/"diagnostics/rev21_multiplatform_business.json"
    out.parent.mkdir(parents=True,exist_ok=True)
    tmp=out.with_suffix(".tmp")
    tmp.write_text(json.dumps(result,ensure_ascii=False,indent=2)+chr(10),encoding="utf-8")
    json.loads(tmp.read_text(encoding="utf-8"))
    tmp.replace(out)
    return result
