from __future__ import annotations
from novelfinder.core.config import derive_project_root

import json
from pathlib import Path

ROOT = derive_project_root()
ARCHIVES = {
    ("zh", "en"): ROOT / "models" / "argos_packages" / "translate-zh_en.argosmodel",
    ("en", "pt"): ROOT / "models" / "argos_packages" / "translate-en_pt.argosmodel",
}


def ensure_argos_packages() -> dict:
    import argostranslate.package as pkg
    installed = {(p.from_code, p.to_code) for p in pkg.get_installed_packages()}
    added = []
    missing_archives = []
    for pair, archive in ARCHIVES.items():
        if pair in installed:
            continue
        if not archive.is_file():
            missing_archives.append(str(archive))
            continue
        pkg.install_from_path(archive)
        added.append({"from": pair[0], "to": pair[1], "archive": str(archive)})
    final = {(p.from_code, p.to_code) for p in pkg.get_installed_packages()}
    required_ready = all(pair in final for pair in ARCHIVES)
    return {
        "ok": required_ready,
        "required_pairs": [f"{a}->{b}" for a, b in ARCHIVES],
        "installed_pairs": sorted(f"{a}->{b}" for a, b in final if (a, b) in ARCHIVES),
        "installed_now": added,
        "missing_archives": missing_archives,
    }


if __name__ == "__main__":
    try:
        print(json.dumps(ensure_argos_packages(), ensure_ascii=False))
    except Exception as exc:
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
