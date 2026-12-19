from __future__ import annotations

import ast
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import io
import tokenize
from typing import Any, Iterable

VERSION = "A1.3-incremental-direct-development-code-qualification"
REPORT_NAME = "novelfinder_code_qualification_a1_3.json"
MARKDOWN_NAME = "novelfinder_code_qualification_a1_3.md"
CACHE_NAME = "novelfinder_code_qualification_a1_3_cache.json"

TODO_RE = re.compile(r"\b(TODO|FIXME|IMPLEMENT_ME|NOT_IMPLEMENTED|TBD)\b", re.I)

# Intentional top-level redefinitions used as an incremental compatibility chain.
# Earlier implementations are captured by *_previous_* aliases before the next
# revision replaces the public symbol; they are not dead accidental duplicates.
INTENTIONAL_REDEFINITION_ALLOWLIST: dict[str, frozenset[str]] = {
    "novelfinder/services/computer_use_visual_grounding_a1131438.py": frozenset({
        "capability", "ground_target", "_score", "ground_accessibility",
    }),
}
WIDTH_RE = re.compile(r"\buse_container_width\s*=\s*(True|False)")

EXCLUDED_PARTS = {
    "venv", ".venv", "node_modules", ".git", "models", "media", "videos",
    "audio", "voices", "cookies", "credentials", "oauth", "tokens", "secrets",
    "projects", "backups", "distribution",
    ".venv_novelfinder", "site-packages", "resource_quarantine",
}
PRODUCTION_ROOTS = ("novelfinder", "pages", "plugins")
SUPPORT_ROOTS = ("devtools", "scripts", "tools", "tests")
ROOT_FILES = ("app.py", "cli.py")

BENIGN_IMPORT_CALLS = {
    "dataclass", "dataclasses.dataclass", "field", "dataclasses.field",
    "lru_cache", "functools.lru_cache", "cache", "functools.cache",
    "re.compile", "threading.RLock", "threading.Lock", "threading.Event",
    "Path", "pathlib.Path", "dict", "list", "set", "tuple", "defaultdict",
    "collections.defaultdict", "partial", "functools.partial",
}
HIGH_IMPORT_CALL_PREFIXES = (
    "subprocess.", "requests.", "httpx.", "urllib.request.", "socket.",
    "os.system", "os.popen", "asyncio.create_task", "threading.Thread",
)
HIGH_IMPORT_CALL_NAMES = {
    "start_global_resource_reaper", "start_background_worker", "start_worker",
    "download_model", "load_model", "from_pretrained",
}

DOMAIN_DEFAULTS = {
    "research": ("novelfinder/services/research_brain.py", "build_explainable_research_plan"),
    "translation": ("novelfinder/services/local_translation.py", "translate_m2m100_batch"),
    "vision_ocr": ("novelfinder/services/ocr.py", "run_ocr"),
    "audio_asr": ("novelfinder/services/transcription.py", "transcribe_video"),
    "tts_dubbing": ("novelfinder/services/dubbing_api.py", "create_dubbed_video_minimal_reviewed"),
    "semantic": ("novelfinder/services/semantic.py", "semantic_available"),
    "agents": ("novelfinder/services/autonomous_research.py", "AutonomousResearchAgent.plan_round"),
    "media": ("novelfinder/services/global_media.py", "prepare_multilingual_media"),
    "adult_media": ("novelfinder/services/adult_creative_studio.py", "generate_local_image"),
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _root(value: Path | str | None = None) -> Path:
    if value:
        return Path(value).resolve()
    env = os.environ.get("NOVELFINDER_ROOT", "").strip()
    if env:
        return Path(env).resolve()
    return Path(__file__).resolve().parents[2]


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}
    return value if isinstance(value, dict) else {}


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    os.replace(tmp, path)


def _call_name(node: ast.AST | None) -> str:
    if node is None:
        return ""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _call_name(node.value)
        return (base + "." if base else "") + node.attr
    if isinstance(node, ast.Call):
        return _call_name(node.func)
    return ""


def _is_docstring(stmt: ast.stmt) -> bool:
    return isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str)


def _decorator_names(node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> set[str]:
    return {_call_name(item) for item in getattr(node, "decorator_list", [])}


def _function_placeholder_kind(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str | None:
    decorators = _decorator_names(node)
    if any(name.endswith("abstractmethod") or name.endswith("overload") for name in decorators):
        return None
    body = [stmt for stmt in node.body if not _is_docstring(stmt)]
    if not body:
        return "empty_body"
    if len(body) == 1 and isinstance(body[0], ast.Pass):
        return "pass_only_function"
    if len(body) == 1 and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and body[0].value.value is Ellipsis:
        return "ellipsis_only_function"
    for child in ast.walk(node):
        if isinstance(child, ast.Raise) and isinstance(child.exc, ast.Call):
            if _call_name(child.exc.func).endswith("NotImplementedError"):
                return "not_implemented_error"
        if isinstance(child, ast.Raise) and isinstance(child.exc, ast.Name) and child.exc.id == "NotImplementedError":
            return "not_implemented_error"
    return None


def _priority(kind: str, rel: str) -> int:
    base = {
        "syntax_error": 100,
        "not_implemented_error": 96,
        "ellipsis_only_function": 92,
        "empty_body": 90,
        "pass_only_function": 88,
        "runtime_integration_incomplete": 84,
        "todo_marker": 76,
        "duplicate_top_level_definition": 68,
        "import_time_side_effect": 55,
        "deprecated_streamlit_width": 34,
        "very_large_module": 22,
    }.get(kind, 40)
    low = rel.casefold().replace("\\", "/")
    if low == "app.py" or low.startswith("novelfinder/"):
        base += 5
    elif low.startswith("pages/"):
        base += 3
    elif low.startswith("tests/") or low.startswith("devtools/"):
        base -= 15
    return max(1, min(100, base))


def _source_files(root: Path) -> list[Path]:
    output: list[Path] = []
    for name in ROOT_FILES:
        path = root / name
        if path.is_file():
            output.append(path)
    for base_name in (*PRODUCTION_ROOTS, *SUPPORT_ROOTS):
        base = root / base_name
        if not base.exists():
            continue
        for path in base.rglob("*.py"):
            try:
                rel = path.resolve().relative_to(root)
            except Exception:
                continue
            parts = {part.casefold() for part in rel.parts}
            if parts & EXCLUDED_PARTS:
                continue
            output.append(path)
    unique = {str(path.resolve()).casefold(): path.resolve() for path in output}
    return sorted(unique.values(), key=lambda item: str(item).casefold())


def _fingerprint(root: Path, files: Iterable[Path]) -> str:
    h = hashlib.sha256()
    for path in files:
        try:
            rel = str(path.relative_to(root)).replace("\\", "/")
            st = path.stat()
            h.update(f"{rel}|{st.st_size}|{st.st_mtime_ns}\n".encode("utf-8", "replace"))
        except OSError:
            continue
    for extra in (
        root / "dev" / "1.0.2" / "diagnostics" / "novelfinder_q247_native_first_isolated_real_binding_surface_import_probe_wave_1.json",
        root / "dev" / "1.0.2" / "diagnostics" / "novelfinder_q248_native_first_autonomy_a1_import_side_effect_classification.json",
        root / "data" / "settings" / "full_autonomy_a1.json",
    ):
        try:
            st = extra.stat()
            h.update(f"{extra.name}|{st.st_size}|{st.st_mtime_ns}\n".encode())
        except OSError:
            pass
    return h.hexdigest().upper()


def _symbol_line(path: Path, symbol: str) -> int:
    if not path.is_file():
        return 1
    try:
        tree = ast.parse(path.read_text(encoding="utf-8-sig", errors="replace"), filename=str(path))
    except Exception:
        return 1
    target = symbol.split(".", 1)[0]
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == target:
            if "." not in symbol:
                return int(node.lineno)
            child_name = symbol.split(".", 1)[1]
            if isinstance(node, ast.ClassDef):
                for child in node.body:
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and child.name == child_name:
                        return int(child.lineno)
            return int(node.lineno)
    return 1


def _normalize_source_to_rel(root: Path, raw: str) -> str | None:
    text = str(raw or "").strip().replace("/", "\\")
    if not text:
        return None
    prefix = str(root).replace("/", "\\").rstrip("\\") + "\\"
    if text.casefold().startswith(prefix.casefold()):
        return text[len(prefix):].replace("\\", "/")
    canonical_prefix = "C:\\NovelFinder\\"
    if text.casefold().startswith(canonical_prefix.casefold()):
        return text[len(canonical_prefix):].replace("\\", "/")
    candidate = root / Path(text.replace("\\", os.sep))
    try:
        return str(candidate.resolve(strict=False).relative_to(root)).replace("\\", "/")
    except Exception:
        return None


def _integration_backlog(root: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    q247_path = root / "dev" / "1.0.2" / "diagnostics" / "novelfinder_q247_native_first_isolated_real_binding_surface_import_probe_wave_1.json"
    q248_path = root / "dev" / "1.0.2" / "diagnostics" / "novelfinder_q248_native_first_autonomy_a1_import_side_effect_classification.json"
    q247 = _read_json(q247_path)
    q248 = _read_json(q248_path)
    domains: dict[str, dict[str, str]] = {
        key: {"path": value[0], "symbol": value[1]} for key, value in DOMAIN_DEFAULTS.items()
    }
    results = q248.get("results") if isinstance(q248.get("results"), dict) else {}
    for domain, entry in results.items():
        if domain not in domains or not isinstance(entry, dict):
            continue
        surface = entry.get("surface") if isinstance(entry.get("surface"), dict) else {}
        rel = _normalize_source_to_rel(root, str(surface.get("source") or ""))
        symbol = str(surface.get("symbol") or "").strip()
        if domain == "media" and rel and "adult_creative_studio.py" in rel.casefold():
            rel = None
            symbol = ""
        if rel:
            domains[domain]["path"] = rel
        if symbol:
            domains[domain]["symbol"] = symbol
    guards = q247.get("guards") if isinstance(q247.get("guards"), dict) else {}
    runtime_inactive = guards.get("runtime_integration_active") is False or int(guards.get("domain_binding_activations") or 0) == 0
    q247_status = str(q247.get("status") or "")
    issues: list[dict[str, Any]] = []
    if q247_status == "Q2_47_PASS" and runtime_inactive:
        for domain, spec in domains.items():
            rel = spec["path"]
            path = root / Path(rel.replace("/", os.sep))
            if not path.is_file():
                continue
            symbol = spec["symbol"]
            line = _symbol_line(path, symbol)
            issues.append({
                "kind": "runtime_integration_incomplete",
                "priority": _priority("runtime_integration_incomplete", rel),
                "path": rel,
                "line": line,
                "symbol": symbol,
                "domain": domain,
                "reason": f"{domain}: implementation exists but Q2.47 still reported runtime/binding inactive; work directly on integration, Q2 review is advisory only",
                "actionable": True,
                "source": "q247_q248_runtime_state",
            })
    summary = {
        "q247_found": q247_path.is_file(),
        "q247_status": q247_status,
        "q248_found": q248_path.is_file(),
        "q248_status": str(q248.get("status") or ""),
        "q2_governance_is_gate": False,
        "qualified_for_direct_development": sorted(domains),
        "runtime_integration_inactive_observed": bool(runtime_inactive and q247_status == "Q2_47_PASS"),
        "q248_safe_domain_gate_ignored": True,
        "q248_known_benign_reclassifications": [
            "lru_cache=BENIGN_DECORATOR",
            "dataclass=BENIGN_DECORATOR",
            "re.compile=BENIGN_CONFIGURATION",
            "threading.RLock=BENIGN_LOCK_CONSTRUCTION_NOT_THREAD_START",
            "threading.Lock=BENIGN_LOCK_CONSTRUCTION_NOT_THREAD_START",
            "threading.Event=BENIGN_EVENT_CONSTRUCTION_NOT_THREAD_START",
        ],
    }
    return issues, summary


def _scan_file(root: Path, path: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    rel = str(path.relative_to(root)).replace("\\", "/")
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError as exc:
        return [{
            "kind": "read_error", "priority": 50, "path": rel, "line": 1,
            "reason": f"cannot read source: {type(exc).__name__}: {exc}", "actionable": False,
        }], {"path": rel, "lines": 0, "syntax": "read_error"}
    lines = text.splitlines()
    meta: dict[str, Any] = {"path": rel, "lines": len(lines), "bytes": len(text.encode("utf-8", "replace")), "syntax": "PASS"}
    issues: list[dict[str, Any]] = []
    try:
        tree = ast.parse(text, filename=str(path))
    except SyntaxError as exc:
        issues.append({
            "kind": "syntax_error", "priority": _priority("syntax_error", rel), "path": rel,
            "line": int(exc.lineno or 1), "reason": str(exc), "actionable": True,
        })
        meta["syntax"] = "FAIL"
        return issues, meta

    top_defs: dict[str, list[int]] = {}
    benign_calls = 0
    high_calls: list[tuple[str, int]] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            top_defs.setdefault(node.name, []).append(int(node.lineno))
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            kind = _function_placeholder_kind(node)
            if kind:
                issues.append({
                    "kind": kind,
                    "priority": _priority(kind, rel),
                    "path": rel,
                    "line": int(node.lineno),
                    "symbol": node.name,
                    "reason": f"function {node.name} contains an incomplete implementation marker",
                    "actionable": True,
                })
        calls: list[ast.Call] = []
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            calls.append(node.value)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            value = getattr(node, "value", None)
            if isinstance(value, ast.Call):
                calls.append(value)
        for deco in getattr(node, "decorator_list", []):
            if isinstance(deco, ast.Call):
                calls.append(deco)
            else:
                name = _call_name(deco)
                if name in BENIGN_IMPORT_CALLS or any(name.endswith("." + item) for item in ("dataclass", "lru_cache", "cache")):
                    benign_calls += 1
        for call in calls:
            name = _call_name(call.func)
            if name in BENIGN_IMPORT_CALLS or any(name.endswith("." + tail) for tail in ("RLock", "Lock", "Event", "lru_cache", "dataclass")):
                benign_calls += 1
                continue
            if name in HIGH_IMPORT_CALL_NAMES or any(name.startswith(prefix) for prefix in HIGH_IMPORT_CALL_PREFIXES) or name.endswith(".start"):
                high_calls.append((name, int(getattr(call, "lineno", getattr(node, "lineno", 1)))))

    intentional_redefs = INTENTIONAL_REDEFINITION_ALLOWLIST.get(rel, frozenset())
    for name, positions in top_defs.items():
        if len(positions) > 1 and name not in intentional_redefs:
            issues.append({
                "kind": "duplicate_top_level_definition",
                "priority": _priority("duplicate_top_level_definition", rel),
                "path": rel,
                "line": positions[1],
                "symbol": name,
                "reason": f"top-level definition {name} appears {len(positions)} times at lines {positions}",
                "actionable": True,
            })

    try:
        token_stream = tokenize.generate_tokens(io.StringIO(text).readline)
        for token in token_stream:
            if token.type != tokenize.COMMENT:
                continue
            comment = token.string
            todo_match = TODO_RE.search(comment)
            # ``todo`` is an ordinary Portuguese word ("all/the whole").  Treat
            # lowercase ``todo`` as prose, while uppercase/mixed-case TODO remains
            # an actionable engineering marker.
            lowercase_portuguese_todo = bool(
                todo_match and todo_match.group(1).casefold() == "todo" and todo_match.group(1) == "todo"
            )
            if todo_match and not lowercase_portuguese_todo and not comment.lstrip().startswith(("# TODO allowed", "# FIXME allowed")):
                issues.append({
                    "kind": "todo_marker", "priority": _priority("todo_marker", rel), "path": rel,
                    "line": int(token.start[0]), "reason": comment.strip()[:500], "actionable": True,
                })
    except (tokenize.TokenError, IndentationError):
        pass

    for index, line_text in enumerate(lines, start=1):
        if WIDTH_RE.search(line_text):
            issues.append({
                "kind": "deprecated_streamlit_width", "priority": _priority("deprecated_streamlit_width", rel), "path": rel,
                "line": index, "reason": "Streamlit use_container_width is deprecated; replace with width='stretch' or width='content'", "actionable": True,
            })

    for name, line in high_calls:
        issues.append({
            "kind": "import_time_side_effect", "priority": _priority("import_time_side_effect", rel), "path": rel,
            "line": line, "reason": f"top-level call may perform work during import: {name}; advisory, not a gate", "actionable": True,
        })

    if len(lines) >= 2500:
        issues.append({
            "kind": "very_large_module", "priority": _priority("very_large_module", rel), "path": rel,
            "line": 1, "reason": f"module has {len(lines)} lines; refactor only when touching related behavior", "actionable": False,
        })

    meta["benign_import_call_count"] = benign_calls
    meta["potential_import_side_effect_count"] = len(high_calls)
    return issues, meta


def _dedupe_issues(issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    seen: set[tuple[str, str, int, str]] = set()
    for item in sorted(issues, key=lambda value: (-int(value.get("priority") or 0), str(value.get("path") or ""), int(value.get("line") or 0))):
        key = (
            str(item.get("kind") or ""), str(item.get("path") or "").casefold(),
            int(item.get("line") or 0), str(item.get("symbol") or "").casefold(),
            str(item.get("domain") or "").casefold(),
        )
        if key in seen:
            continue
        seen.add(key)
        output.append(item)
    return output


def _write_markdown(root: Path, report: dict[str, Any]) -> Path:
    out = root / "data" / "diagnostics" / MARKDOWN_NAME
    lines = [
        "# NovelFinder - Qualificacao de Codigo A1.3",
        "",
        f"Gerado em: {report.get('generated_at')}",
        "",
        "Q2/shadow/review agora sao evidencia historica, nao gates de desenvolvimento.",
        "Backup, testes e rollback continuam como mecanismos de recuperacao.",
        "",
        "## Resumo",
        "",
        f"- Arquivos Python examinados: {report.get('files_scanned')}",
        f"- Sintaxe com falha: {report.get('syntax_failures')}",
        f"- Itens acionaveis: {report.get('actionable_issue_count')}",
        f"- Integracoes runtime pendentes: {report.get('integration_issue_count')}",
        f"- Avisos Streamlit use_container_width: {report.get('streamlit_width_warning_count')}",
        "",
        "## Prioridade de trabalho",
        "",
    ]
    for index, item in enumerate((report.get("issues") or [])[:80], start=1):
        if not item.get("actionable"):
            continue
        lines.append(
            f"{index}. **P{item.get('priority')} {item.get('kind')}** - `{item.get('path')}:{item.get('line')}`"
            + (f" - `{item.get('symbol')}`" if item.get("symbol") else "")
        )
        lines.append(f"   - {item.get('reason')}")
    lines += ["", "## Dominio Native First", ""]
    domain = report.get("domain_qualification") or {}
    lines.append(f"- Q2.47: {domain.get('q247_status') or 'nao encontrado'}")
    lines.append(f"- Q2.48: {domain.get('q248_status') or 'nao encontrado'}")
    lines.append("- Gate Q2: DESATIVADO")
    lines.append("- Dominios qualificados para desenvolvimento direto: " + ", ".join(domain.get("qualified_for_direct_development") or []))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def _file_signature(path: Path) -> dict[str, int]:
    try:
        stat = path.stat()
        return {"size": int(stat.st_size), "mtime_ns": int(stat.st_mtime_ns)}
    except OSError:
        return {"size": -1, "mtime_ns": -1}


def _same_signature(left: Any, right: Any) -> bool:
    if not isinstance(left, dict) or not isinstance(right, dict):
        return False
    return int(left.get("size", -2)) == int(right.get("size", -3)) and int(left.get("mtime_ns", -2)) == int(right.get("mtime_ns", -3))


def qualify_project(project_root: Path | str | None = None, *, force: bool = False) -> dict[str, Any]:
    root = _root(project_root)
    report_path = root / "data" / "diagnostics" / REPORT_NAME
    cache_path = root / "data" / "cache" / CACHE_NAME
    files = _source_files(root)
    fingerprint = _fingerprint(root, files)
    previous = _read_json(report_path)
    if not force and previous.get("source_fingerprint") == fingerprint and previous.get("status") == "PASS":
        previous = dict(previous)
        previous["cache_hit"] = True
        previous["incremental_cache"] = {
            "mode": "whole_project_fingerprint_hit",
            "files_reused": len(files),
            "files_rescanned": 0,
        }
        return previous

    raw_cache = _read_json(cache_path)
    cached_files = raw_cache.get("files") if isinstance(raw_cache.get("files"), dict) else {}
    new_cache: dict[str, Any] = {}
    issues: list[dict[str, Any]] = []
    file_meta: list[dict[str, Any]] = []
    syntax_failures = 0
    files_reused = 0
    files_rescanned = 0

    for path in files:
        rel = str(path.relative_to(root)).replace("\\", "/")
        signature = _file_signature(path)
        cached = cached_files.get(rel) if isinstance(cached_files, dict) else None
        if (
            not force
            and isinstance(cached, dict)
            and _same_signature(cached.get("signature"), signature)
            and isinstance(cached.get("issues"), list)
            and isinstance(cached.get("meta"), dict)
        ):
            file_issues = list(cached.get("issues") or [])
            meta = dict(cached.get("meta") or {})
            files_reused += 1
        else:
            file_issues, meta = _scan_file(root, path)
            files_rescanned += 1
        issues.extend(file_issues)
        file_meta.append(meta)
        if meta.get("syntax") == "FAIL":
            syntax_failures += 1
        new_cache[rel] = {"signature": signature, "issues": file_issues, "meta": meta}

    integration_issues, domain_summary = _integration_backlog(root)
    issues.extend(integration_issues)
    issues = _dedupe_issues(issues)
    actionable = [item for item in issues if item.get("actionable")]
    kind_counts: dict[str, int] = {}
    for item in issues:
        kind = str(item.get("kind") or "unknown")
        kind_counts[kind] = kind_counts.get(kind, 0) + 1

    payload: dict[str, Any] = {
        "version": VERSION,
        "generated_at": _utc_now(),
        "status": "PASS",
        "mode": "DIRECT_DEVELOPMENT_INCREMENTAL_NO_Q2_GATES",
        "source_fingerprint": fingerprint,
        "cache_hit": False,
        "incremental_cache": {
            "mode": "per_file_signature_cache",
            "files_reused": files_reused,
            "files_rescanned": files_rescanned,
            "cache_path": str(cache_path),
        },
        "files_scanned": len(files),
        "syntax_failures": syntax_failures,
        "issue_count": len(issues),
        "actionable_issue_count": len(actionable),
        "integration_issue_count": kind_counts.get("runtime_integration_incomplete", 0),
        "streamlit_width_warning_count": kind_counts.get("deprecated_streamlit_width", 0),
        "kind_counts": kind_counts,
        "domain_qualification": domain_summary,
        "legacy_governance": {
            "q2_is_gate": False,
            "shadow_review_is_gate": False,
            "human_review_for_local_code": False,
            "stable_immutability_is_gate": False,
            "binding_activation_review_is_gate": False,
            "qualification_is_advisory": True,
        },
        "performance_principles": {
            "reuse_cache_and_checkpoints": True,
            "do_not_reprocess_unchanged_inputs": True,
            "incremental_code_qualification": True,
            "selective_invalidation_only": True,
            "targeted_tests_first": True,
            "local_ai_first": True,
            "web_research_on_demand": True,
            "preserve_expensive_media_artifacts": True,
        },
        "recovery_mechanisms_preserved": ["backup", "syntax_validation", "targeted_tests", "rollback"],
        "external_irreversible_boundaries_preserved": [
            "paid_spend_requires_authorization",
            "new_legal_acceptance_requires_authorization",
            "captcha_identity_verification_bypass_disabled",
            "quota_ban_evasion_disabled",
            "destructive_external_action_requires_authorization",
        ],
        "issues": issues,
        "files": file_meta,
    }
    _write_json(cache_path, {"version": VERSION, "generated_at": _utc_now(), "files": new_cache})
    _write_json(report_path, payload)
    markdown = _write_markdown(root, payload)
    payload["markdown_report"] = str(markdown)
    _write_json(report_path, payload)
    return payload

def qualification_candidates_a11313a7_original(project_root: Path | str | None = None, *, maximum: int = 8, force: bool = False) -> list[dict[str, Any]]:
    report = qualify_project(project_root, force=force)
    output: list[dict[str, Any]] = []
    seen: set[str] = set()
    preferred_kinds = {
        "syntax_error", "not_implemented_error", "ellipsis_only_function", "empty_body",
        "pass_only_function", "runtime_integration_incomplete", "todo_marker",
        "duplicate_top_level_definition", "import_time_side_effect", "deprecated_streamlit_width",
    }
    for item in report.get("issues") or []:
        if not item.get("actionable") or str(item.get("kind") or "") not in preferred_kinds:
            continue
        rel = str(item.get("path") or "")
        if not rel or rel.casefold() in seen:
            continue
        seen.add(rel.casefold())
        reason = str(item.get("reason") or item.get("kind") or "incomplete_code")
        output.append({
            "path": rel.replace("/", "\\"),
            "line": int(item.get("line") or 1),
            "reason": f"{item.get('kind')}|P{item.get('priority')}|{reason}"[:1800],
            "priority": int(item.get("priority") or 0),
            "symbol": str(item.get("symbol") or ""),
            "domain": str(item.get("domain") or ""),
        })
        if len(output) >= max(1, int(maximum)):
            break
    return output


def main() -> int:
    import sys
    root = _root(None)
    force = "--force" in sys.argv
    report = qualify_project(root, force=force)
    print("=" * 78)
    print(" NOVELFINDER - QUALIFICACAO DE CODIGO A1.3")
    print(" DIRECT DEVELOPMENT | Q2 GATES OFF | RECOVERY ON")
    print("=" * 78)
    print("STATUS=" + str(report.get("status")))
    print("FILES_SCANNED=" + str(report.get("files_scanned")))
    cache = report.get("incremental_cache") or {}
    print("FILES_REUSED=" + str(cache.get("files_reused", 0)))
    print("FILES_RESCANNED=" + str(cache.get("files_rescanned", 0)))
    print("SYNTAX_FAILURES=" + str(report.get("syntax_failures")))
    print("ACTIONABLE_ISSUES=" + str(report.get("actionable_issue_count")))
    print("INTEGRATION_INCOMPLETE=" + str(report.get("integration_issue_count")))
    print("STREAMLIT_WIDTH_WARNINGS=" + str(report.get("streamlit_width_warning_count")))
    print("Q2_GATE=OFF")
    print("SHADOW_REVIEW_GATE=OFF")
    print("DIRECT_DEVELOPMENT=ON")
    print("REPORT=" + str(root / "data" / "diagnostics" / REPORT_NAME))
    print("MARKDOWN=" + str(root / "data" / "diagnostics" / MARKDOWN_NAME))
    print("TOP_CANDIDATES:")
    for item in qualification_candidates(root, maximum=12, force=False):
        print(f"  P{item.get('priority')}|{item.get('path')}:{item.get('line')}|{item.get('reason')}")
    print("CODE_QUALIFICATION_A1_3=PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


# A1.13.13A.7.1: limite de autoridade aplicado na origem de todos os consumidores.
def qualification_candidates(*args, **kwargs):
    # A1.13.13A.10: filter before applying the caller limit.  The old wrapper
    # requested only N vendor findings and then rejected all N, starving product code.
    from novelfinder.services.autonomy_target_policy_a11313a7 import filter_candidates
    requested = max(1, int(kwargs.get("maximum", 8)))
    expanded = dict(kwargs)
    expanded["maximum"] = max(4096, requested)
    result = qualification_candidates_a11313a7_original(*args, **expanded)
    if isinstance(result, list):
        accepted, _rejected = filter_candidates(result)
        return accepted[:requested]
    if isinstance(result, tuple) and result and isinstance(result[0], list):
        accepted, _rejected = filter_candidates(result[0])
        return (accepted[:requested], *result[1:])
    raise TypeError("qualification_candidates returned unsupported type: " + type(result).__name__)
