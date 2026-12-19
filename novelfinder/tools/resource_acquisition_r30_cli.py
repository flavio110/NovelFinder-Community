from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from novelfinder.services.resource_acquisition_engine_r30 import ResourceAcquisitionEngineR30
from novelfinder.services.resource_broker_r30 import ResourceBrokerR30
from novelfinder.services.resource_catalog_r30 import ResourceCatalogR30, project_root
from novelfinder.services.resource_live_discovery_r30 import ResourceLiveDiscoveryR30

VERSION = "3.0"


def write_summary(payload: Dict[str, Any]) -> Path:
    path = project_root() / "data" / "diagnostics" / "resource_intelligence_r30_last_run.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)
    return path


def main() -> int:
    p = argparse.ArgumentParser(description="NovelFinder Resource Intelligence R3.0")
    p.add_argument("--network", action="store_true", help="Enable live internet discovery")
    p.add_argument("--offline", action="store_true", help="Force local-only discovery")
    p.add_argument("--status", action="store_true", help="Show catalog status only")
    p.add_argument("--capability", default=None, help="Rank a capability after discovery")
    p.add_argument("--plan", default=None, help="Create acquisition plan for resource id")
    p.add_argument("--install", default=None, help="Install approved isolated wheel resource id")
    p.add_argument("--yes", action="store_true", help="Explicit approval for --install")
    p.add_argument("--max-remote", type=int, default=4)
    args = p.parse_args()

    catalog = ResourceCatalogR30()
    engine = ResourceAcquisitionEngineR30(catalog)
    broker = ResourceBrokerR30(catalog)

    if args.status:
        payload = {"version": VERSION, "mode": "status", "catalog": catalog.summary()}
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    if args.plan:
        print(json.dumps(engine.plan(args.plan), ensure_ascii=False, indent=2))
        return 0
    if args.install:
        result = engine.install_isolated_wheel(args.install, approved=args.yes)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok") else 2

    allow_network = policy_dynamic_value('dyn_fedfc7b595fa5b6fdba69501', bool(args.network and not args.offline))
    discovery = ResourceLiveDiscoveryR30(max_remote_per_lane=args.max_remote)
    local_inventory = discovery.discover(allow_network=False)
    resources = policy_dynamic_value('dyn_71188767abd45e5e2e2d8b4f', discovery.discover(allow_network=allow_network))
    ingest = engine.ingest(resources, local_inventory=local_inventory)

    ranked = broker.rank(args.capability, limit=10, allow_unready=True) if args.capability else []
    payload = {
        "version": VERSION,
        "mode": "live" if allow_network else "offline",
        "stable_code_self_modification": False,
        "auto_install": False,
        "discovered_this_run": len(resources),
        "ingest": ingest,
        "catalog": catalog.summary(),
        "capability": args.capability,
        "ranked": ranked,
    }
    path = write_summary(payload)
    payload["summary_path"] = str(path)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
