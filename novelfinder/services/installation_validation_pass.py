from __future__ import annotations

import importlib.metadata
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from packaging.requirements import Requirement

VERSION = "1.0.1-installation-validation-pass-r1"
REPORT_RELATIVE = Path("data") / "diagnostics" / "installation_validation_pass.json"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _requirements_status(path: Path) -> dict[str, Any]:
    rows=[]; failures=[]
    if not path.is_file():
        return {"ok":False,"reason":"requirements_missing","rows":[],"failures":["requirements.txt"]}
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line=raw.strip()
        if not line or line.startswith("#"):
            continue
        try:
            req=Requirement(line)
            installed=importlib.metadata.version(req.name)
            ok=(not req.specifier) or req.specifier.contains(installed, prereleases=True)
            row={"requirement":line,"distribution":req.name,"installed":installed,"ok":bool(ok)}
        except importlib.metadata.PackageNotFoundError:
            row={"requirement":line,"distribution":Requirement(line).name,"installed":"","ok":False,"reason":"missing"}
        except Exception as exc:
            row={"requirement":line,"distribution":"","installed":"","ok":False,"reason":f"{type(exc).__name__}: {exc}"}
        rows.append(row)
        if not row["ok"]:
            failures.append(row)
    return {"ok":not failures,"rows":rows,"failures":failures}


def run_installation_validation_pass(root: str | Path, *, patch_id: str = "postinstall-verify-r1", record: bool = True) -> dict[str, Any]:
    root_path=Path(root).resolve()
    from novelfinder.services.installation_integrity import verify_code_installation
    from novelfinder.services.stable_core_certifier import collect_core_evidence
    from novelfinder.services.dubbing import resolve_ffmpeg_executable

    venv_python=root_path/"venv"/"Scripts"/"python.exe" if os.name=="nt" else root_path/"venv"/"bin"/"python"
    code=verify_code_installation(root_path,verify_changed_python_syntax=True)
    requirements=_requirements_status(root_path/"requirements.txt")
    core=collect_core_evidence(root_path)
    ffmpeg=str(resolve_ffmpeg_executable() or "")
    checks={
        "running_project_python": Path(sys.executable).is_file(),
        "venv_python_present": venv_python.is_file(),
        "code_installation": bool(code.get("ok")),
        "requirements_satisfied": bool(requirements.get("ok")),
        "ffmpeg_available": bool(ffmpeg),
        "stable_core_functional": bool(core.get("all_functional")),
    }
    passed=all(checks.values())
    evidence=None
    if record:
        from novelfinder.services.stability_certification import record_installer_pass
        evidence=record_installer_pass(root_path,patch_id=f"{VERSION}:{patch_id}",success=passed)
    report={
        "version":VERSION,
        "timestamp_utc":_now(),
        "patch_id":patch_id,
        "passed":passed,
        "checks":checks,
        "python":sys.executable,
        "venv_python":str(venv_python),
        "requirements":requirements,
        "code":code,
        "ffmpeg":ffmpeg,
        "core_all_functional":bool(core.get("all_functional")),
        "installer_consecutive_passes":int((evidence or {}).get("installer_consecutive_passes") or 0),
        "policy":{"downloads":0,"uploads":0,"package_installs":0,"destructive_changes":0},
    }
    out=root_path/REPORT_RELATIVE
    out.parent.mkdir(parents=True,exist_ok=True)
    tmp=out.with_suffix(out.suffix+".tmp")
    tmp.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    os.replace(tmp,out)
    return report


__all__=["run_installation_validation_pass"]
