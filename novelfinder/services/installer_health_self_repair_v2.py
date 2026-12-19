from __future__ import annotations
import hashlib, json, os, shutil, time
from pathlib import Path
from typing import Any, Iterable

VERSION = "1.2-optimization-11-installer-health-self-repair"

PRESERVE_DEFAULT = (
    ".env",
    "data/credentials",
    "data/projects",
    "data/models",
    "data/voices",
    "data/memory",
    "data/translations",
    "data/downloads",
    "data/outputs",
)

def sha256_file(path: str | Path) -> str:
    p = Path(path)
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def json_document_status(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    if not p.is_file():
        return {"ok": False, "reason": "missing", "path": str(p)}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:
        return {"ok": False, "reason": "invalid_json", "error": str(exc), "path": str(p)}
    return {"ok": isinstance(data, dict), "reason": "ok" if isinstance(data, dict) else "not_object",
            "path": str(p), "keys": sorted(data.keys()) if isinstance(data, dict) else []}

def manifest_scan(root: str | Path, manifest_path: str | Path) -> dict[str, Any]:
    root = Path(root)
    mp = Path(manifest_path)
    status = json_document_status(mp)
    if not status["ok"]:
        return {"ok": False, "manifest": status, "missing": [], "changed": [], "checked": 0}
    data = json.loads(mp.read_text(encoding="utf-8"))
    missing = []
    changed = []
    checked = 0
    for rel, expected in (data.get("files") or {}).items():
        p = root / rel
        if not p.is_file():
            missing.append(rel)
            continue
        checked += 1
        if sha256_file(p).casefold() != str(expected).casefold():
            changed.append(rel)
    return {"ok": not missing and not changed, "manifest": status, "missing": missing,
            "changed": changed, "checked": checked, "release": data.get("release")}

def preservation_plan(root: str | Path, preserve: Iterable[str] | None = None) -> dict[str, Any]:
    root = Path(root)
    rows = []
    for rel in preserve or PRESERVE_DEFAULT:
        p = root / rel
        rows.append({
            "path": rel,
            "exists": p.exists(),
            "kind": "dir" if p.is_dir() else "file" if p.is_file() else "missing",
        })
    return {"version": VERSION, "root": str(root), "items": rows}

def repair_plan(scan: dict[str, Any]) -> dict[str, Any]:
    missing = list(scan.get("missing") or [])
    changed = list(scan.get("changed") or [])
    files = sorted(set(missing + changed))
    return {
        "version": VERSION,
        "needs_repair": bool(files),
        "files": files,
        "count": len(files),
        "strategy": "replace_only_failed_code_files" if files else "none",
    }

def backup_plan(root: str | Path, files: Iterable[str], backup_root: str | Path) -> dict[str, Any]:
    root = Path(root)
    backup_root = Path(backup_root)
    rows = []
    for rel in files:
        src = root / rel
        dst = backup_root / rel
        rows.append({"rel": rel, "src": str(src), "dst": str(dst), "exists": src.is_file()})
    return {"version": VERSION, "backup_root": str(backup_root), "files": rows}

def stage_install(*, source_root: str | Path, target_root: str | Path,
                  files: Iterable[str]) -> dict[str, Any]:
    src_root = Path(source_root)
    dst_root = Path(target_root)
    staged = []
    missing = []
    for rel in files:
        src = src_root / rel
        dst = dst_root / rel
        if not src.is_file():
            missing.append(rel)
            continue
        staged.append({"rel": rel, "src": str(src), "dst": str(dst), "sha256": sha256_file(src)})
    return {"ready": not missing, "staged": staged, "missing_payload": missing}

def verify_staged(staged: Iterable[dict[str, Any]]) -> dict[str, Any]:
    bad = []
    checked = 0
    for item in staged:
        src = Path(item["src"])
        expected = str(item["sha256"])
        checked += 1
        if not src.is_file() or sha256_file(src).casefold() != expected.casefold():
            bad.append(item["rel"])
    return {"ok": not bad, "checked": checked, "bad": bad}

def rollback_decision(*, post_scan_ok: bool, backup_ready: bool,
                      changed_files: int, import_ok: bool) -> dict[str, Any]:
    reasons = []
    if not post_scan_ok:
        reasons.append("post_manifest_failed")
    if not import_ok:
        reasons.append("import_smoke_failed")
    rollback = bool(reasons and backup_ready and changed_files > 0)
    return {"rollback": rollback, "reasons": reasons,
            "action": "restore_backup" if rollback else "keep_installation"}

def install_gate(*, payload_manifest_ok: bool, source_files_ok: bool,
                 backup_ready: bool, preservation_ok: bool) -> dict[str, Any]:
    reasons = []
    if not payload_manifest_ok:
        reasons.append("payload_manifest_invalid")
    if not source_files_ok:
        reasons.append("payload_files_invalid")
    if not backup_ready:
        reasons.append("backup_not_ready")
    if not preservation_ok:
        reasons.append("preservation_check_failed")
    return {"ready": not reasons, "reasons": reasons}

def safe_copy_file(src: str | Path, dst: str | Path) -> dict[str, Any]:
    src = Path(src)
    dst = Path(dst)
    if not src.is_file():
        return {"ok": False, "reason": "source_missing"}
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(dst.suffix + ".installing")
    shutil.copy2(src, tmp)
    if sha256_file(src) != sha256_file(tmp):
        tmp.unlink(missing_ok=True)
        return {"ok": False, "reason": "hash_mismatch_after_copy"}
    os.replace(tmp, dst)
    return {"ok": True, "path": str(dst), "sha256": sha256_file(dst)}

def save_report(path: str | Path, data: dict[str, Any]) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    payload = dict(data)
    payload["version"] = VERSION
    payload["timestamp"] = time.time()
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    json.loads(tmp.read_text(encoding="utf-8"))
    os.replace(tmp, p)
    return p
