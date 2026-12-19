from __future__ import annotations

import ast
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import py_compile
import shutil
from typing import Any

VERSION = "A1.3-deterministic-speed-optimizer"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _root(value: Path | str | None = None) -> Path:
    if value:
        return Path(value).resolve()
    env = os.environ.get("NOVELFINDER_ROOT", "").strip()
    if env:
        return Path(env).resolve()
    return Path(__file__).resolve().parents[2]


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest().upper()


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    os.replace(tmp, path)


def _candidate_files(root: Path) -> list[Path]:
    # Fast path: reuse the incremental qualifier's backlog instead of reparsing the tree.
    qualification = _read_json(root / "data" / "diagnostics" / "novelfinder_code_qualification_a1_3.json")
    if qualification.get("status") == "PASS" and isinstance(qualification.get("issues"), list):
        rels = []
        for item in qualification.get("issues") or []:
            if not isinstance(item, dict) or item.get("kind") != "deprecated_streamlit_width":
                continue
            rel = str(item.get("path") or "").strip().replace("/", os.sep).replace("\\", os.sep)
            if rel:
                rels.append(root / rel)
        if rels or int(qualification.get("streamlit_width_warning_count") or 0) == 0:
            unique = {str(path.resolve(strict=False)).casefold(): path.resolve(strict=False) for path in rels if path.is_file()}
            return sorted(unique.values(), key=lambda p: str(p).casefold())

    output: list[Path] = []
    app = root / "app.py"
    if app.is_file():
        output.append(app)
    for base_name in ("pages", "novelfinder"):
        base = root / base_name
        if not base.exists():
            continue
        for path in base.rglob("*.py"):
            low = {part.casefold() for part in path.parts}
            if low & {"venv", ".venv", "backups", "models", "media", "projects", ".git"}:
                continue
            output.append(path)
    unique = {str(path.resolve()).casefold(): path.resolve() for path in output}
    return sorted(unique.values(), key=lambda p: str(p).casefold())


def _line_offsets(text: str) -> list[int]:
    offsets = [0]
    total = 0
    for line in text.splitlines(keepends=True):
        total += len(line)
        offsets.append(total)
    return offsets


def _abs_offset(offsets: list[int], line: int, col: int) -> int:
    index = max(0, min(len(offsets) - 1, line - 1))
    return offsets[index] + col


def _streamlit_replacements(path: Path) -> list[tuple[int, int, str]]:
    text = path.read_text(encoding="utf-8-sig", errors="strict")
    tree = ast.parse(text, filename=str(path))
    offsets = _line_offsets(text)
    replacements: list[tuple[int, int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if any(keyword.arg == "width" for keyword in node.keywords):
            continue
        for keyword in node.keywords:
            if keyword.arg != "use_container_width":
                continue
            value = keyword.value
            if not isinstance(value, ast.Constant) or not isinstance(value.value, bool):
                continue
            if not all(hasattr(keyword, attr) for attr in ("lineno", "col_offset", "end_lineno", "end_col_offset")):
                continue
            start = _abs_offset(offsets, int(keyword.lineno), int(keyword.col_offset))
            end = _abs_offset(offsets, int(keyword.end_lineno), int(keyword.end_col_offset))
            replacement = 'width="stretch"' if value.value else 'width="content"'
            replacements.append((start, end, replacement))
    return replacements


def _apply_replacements(text: str, replacements: list[tuple[int, int, str]]) -> str:
    result = text
    for start, end, replacement in sorted(replacements, key=lambda item: item[0], reverse=True):
        result = result[:start] + replacement + result[end:]
    return result


def _update_manifest(root: Path, changed: list[Path]) -> dict[str, Any]:
    manifest = root / "CODE_MANIFEST_V09114_R32.json"
    if not manifest.is_file():
        return {"updated": False, "paths": []}
    document = _read_json(manifest)
    files = document.get("files")
    if not isinstance(files, dict):
        return {"updated": False, "paths": []}
    updated: list[str] = []
    for path in changed:
        try:
            rel = str(path.resolve().relative_to(root)).replace("\\", "/")
        except Exception:
            continue
        key = rel if rel in files else rel.replace("/", "\\") if rel.replace("/", "\\") in files else None
        if key:
            files[key] = _sha256(path).lower()
            updated.append(key)
    if updated:
        _write_json(manifest, document)
    return {"updated": bool(updated), "paths": updated}


def apply_deterministic_fast_fixes(project_root: Path | str | None = None, *, maximum_files: int = 50) -> dict[str, Any]:
    root = _root(project_root)
    candidates: list[tuple[Path, list[tuple[int, int, str]]]] = []
    for path in _candidate_files(root):
        if len(candidates) >= max(1, int(maximum_files)):
            break
        try:
            replacements = _streamlit_replacements(path)
        except Exception:
            continue
        if replacements:
            candidates.append((path, replacements))

    report: dict[str, Any] = {
        "version": VERSION,
        "generated_at": _utc_now(),
        "candidate_file_count": len(candidates),
        "replacement_count": sum(len(items) for _, items in candidates),
        "changed_files": [],
        "status": "NO_CHANGES" if not candidates else "STARTING",
    }
    if not candidates:
        out = root / "data" / "diagnostics" / "speed_optimizer_a13_latest.json"
        _write_json(out, report)
        return report

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backup = root / "backups" / "speed_optimizer_a13" / stamp
    backup.mkdir(parents=True, exist_ok=True)
    manifest = root / "CODE_MANIFEST_V09114_R32.json"
    if manifest.is_file():
        target = backup / "CODE_MANIFEST_V09114_R32.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(manifest, target)

    changed: list[Path] = []
    try:
        for path, replacements in candidates:
            rel = path.resolve().relative_to(root)
            destination = backup / rel
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, destination)
            original = path.read_text(encoding="utf-8-sig", errors="strict")
            updated = _apply_replacements(original, replacements)
            if updated == original:
                continue
            tmp = path.with_suffix(path.suffix + ".a13tmp")
            tmp.write_text(updated, encoding="utf-8")
            os.replace(tmp, path)
            py_compile.compile(str(path), doraise=True)
            changed.append(path)
        manifest_result = _update_manifest(root, changed)
        report.update({
            "status": "PASS",
            "backup": str(backup),
            "changed_files": [str(path.relative_to(root)).replace("\\", "/") for path in changed],
            "manifest": manifest_result,
        })
    except Exception as exc:
        for path, _ in candidates:
            try:
                rel = path.resolve().relative_to(root)
            except Exception:
                continue
            source = backup / rel
            if source.is_file():
                shutil.copy2(source, path)
        manifest_backup = backup / "CODE_MANIFEST_V09114_R32.json"
        if manifest_backup.is_file():
            shutil.copy2(manifest_backup, manifest)
        report.update({
            "status": "FAIL_ROLLED_BACK",
            "error_type": type(exc).__name__,
            "error": str(exc)[:2000],
            "backup": str(backup),
        })

    out = root / "data" / "diagnostics" / "speed_optimizer_a13_latest.json"
    _write_json(out, report)
    return report


def main() -> int:
    root = _root(None)
    result = apply_deterministic_fast_fixes(root)
    print("=" * 78)
    print(" NOVELFINDER - SPEED OPTIMIZER A1.3")
    print(" DETERMINISTIC FAST FIXES | NO LLM | NO WEB | BACKUP/COMPILE/ROLLBACK")
    print("=" * 78)
    print("STATUS=" + str(result.get("status")))
    print("CANDIDATE_FILES=" + str(result.get("candidate_file_count")))
    print("REPLACEMENTS=" + str(result.get("replacement_count")))
    print("CHANGED_FILES=" + str(len(result.get("changed_files") or [])))
    if result.get("backup"):
        print("BACKUP=" + str(result.get("backup")))
    print("REPORT=" + str(root / "data" / "diagnostics" / "speed_optimizer_a13_latest.json"))
    return 0 if result.get("status") in {"PASS", "NO_CHANGES"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
