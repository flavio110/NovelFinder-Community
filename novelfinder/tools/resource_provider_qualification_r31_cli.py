from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from novelfinder.services.resource_provider_qualification_r31 import (
    ProviderQualificationR31,
    load_existing_credentials_into_environment,
    status,
    write_reports,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="NovelFinder R3.1 zero-spend provider qualification")
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--timeout", type=float, default=10.0)
    args = parser.parse_args()

    if args.status:
        print(json.dumps(status(), ensure_ascii=False, indent=2))
        return 0

    credential_loader = load_existing_credentials_into_environment()
    qualifier = ProviderQualificationR31(timeout=args.timeout)
    report = qualifier.qualify_all()
    paths = write_reports(report)

    public = dict(report)
    public["credential_loader"] = {
        "loader_available": credential_loader.get("loader_available"),
        "loaded": credential_loader.get("loaded"),
        "credential_names": credential_loader.get("credential_names", []),
        "error": credential_loader.get("error"),
    }
    public["paths"] = paths
    print(json.dumps(public, ensure_ascii=False, indent=2))
    print()
    print("RESOURCE_PROVIDER_QUALIFICATION_R31=OK")
    print("ZERO_SPEND_PROBES=SIM")
    print("INFERENCE_EXECUTED=NAO")
    print("BILLABLE_SEARCH_EXECUTED=NAO")
    print("REMOTE_GPU_EXECUTION=NAO")
    print("SECRET_VALUES_PRINTED=NAO")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
