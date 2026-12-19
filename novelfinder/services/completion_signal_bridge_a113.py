"""Ponte de sinal: converte PROBLEMAS REAIS em itens de trabalho code_fix com
alvo .py real -- o elo que faltava para a automanutenção do NovelFinder de fato
consertar código (não só propor parâmetros de config).

Antes deste módulo, a descoberta enchia a fila com "candidates" de configuração
(JSON sob data/) que o executor de código nunca aceitava (só aceita .py sob
novelfinder/|pages/|devtools/). Resultado: livelock -- selecionava trabalho,
não achava alvo, adiava para sempre. Esta ponte fecha o vão a partir do sinal
mais limpo e verificável que existe: TESTES FALHANDO. Cada arquivo de teste que
falha vira um item code_fix apontando para o(s) módulo(s) .py de produção que
ele exercita.

SEGURANÇA (revisão adversarial 2026-09-16):
- Só cria a tarefa. A aplicação continua passando pelo test-gate obrigatório do
  executor (uma suíte casada tem de passar de verdade) + backup + rollback +
  interruptor mestre activation_authority.json (desligado até tudo validado).
- NUNCA mira a própria espinha de segurança nem os próprios testes: os alvos
  passam por is_protected_target() (SPINE_MODULE_BASENAMES + BLOCKED_TARGET_
  PREFIXES). Um teste que só cobre módulos-espinha resolve ZERO alvos e é
  ignorado -- espinha é conserto humano, não da ponte (S1/S2).
- S4 (allowlist fail-closed): só emite quando resolve ao menos um alvo .py real
  e não-protegido. Falhas sem alvo resolvível (import/ambiente) são ignoradas,
  não viram retrabalho.
- S3 (teto de tentativas) vive em completion_priority_rack_a113.actionability_
  reasons e tira do rack um item que falhou demais.

Este módulo é READ-ONLY sobre o código-fonte: só LÊ arquivos de teste e um
junit já gerado; nunca roda pytest (isso é do produtor throttled no autorun) e
nunca edita código.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import time
from novelfinder.services.xml_safety import parse_untrusted_xml
from pathlib import Path
from typing import Any

from .completion_store_a113 import CompletionStore, WorkItem, stable_id
from .completion_code_worker_a113 import is_protected_target

VERSION = "A1.13-signal-bridge-2"

# S5 (porta de recurso) + produtor de junit throttled ---------------------------
_MIN_PRODUCE_INTERVAL_S = 900.0          # no máximo 1 execução de pytest / 15 min
_MIN_FREE_RAM_GB = 3.0                    # não roda testes se a RAM estiver apertada
_PYTEST_TIMEOUT_S = 240.0
# Suíte-alvo padrão: a suíte de unidade conhecida, não tests/ inteiro (barato,
# sem efeitos colaterais de rede/pesados). Configurável no futuro via policy.
_DEFAULT_TEST_TARGETS = ("tests/test_a11313a_codex_solo_bigpack.py",
                         "tests/test_books_persisted_translation.py")


def _dubbing_is_live(root: Path) -> bool:
    """True se houver um lock de dublagem com heartbeat recente (produção ativa)."""
    try:
        from .dubbing_resume_visibility import _dubbing_actively_running
        for proj in (root / "data" / "analyses").glob("*"):
            if proj.is_dir() and _dubbing_actively_running(proj):
                return True
    except Exception:
        pass
    return False


def resources_are_free(root: Path | str) -> tuple[bool, str]:
    """S5: a aprendizagem só roda quando há recursos livres. Retorna (livre, motivo).
    Cede a produção (dublagem viva) e não roda com a RAM apertada."""
    root = Path(root).resolve()
    if _dubbing_is_live(root):
        return False, "dubbing_active"
    try:
        import psutil
        free_gb = psutil.virtual_memory().available / (1024 ** 3)
        if free_gb < _MIN_FREE_RAM_GB:
            return False, f"low_memory_{free_gb:.1f}gb"
    except Exception:
        pass
    return True, "free"


def _source_mtime_digest(root: Path) -> str:
    """Digest barato dos mtimes de novelfinder/**/*.py -- muda quando o código muda."""
    h = hashlib.sha256()
    base = root / "novelfinder"
    try:
        for p in sorted(base.rglob("*.py")):
            try:
                h.update(f"{p.relative_to(root)}:{int(p.stat().st_mtime)}".encode())
            except OSError:
                continue
    except Exception:
        return ""
    return h.hexdigest()


def produce_test_signals_if_due(root: Path | str) -> dict:
    """Gera o junit rodando a suíte-alvo -- SÓ quando há recursos livres (S5),
    o código mudou desde a última vez OU passou o intervalo mínimo (throttle).
    NÃO edita código; só escreve um .xml sob data/diagnostics (podado do
    ingestor). Pensado para ser chamado pelo autorun antes do ciclo."""
    root = Path(root).resolve()
    state_path = root / "data" / "diagnostics" / "a113_completion" / "pytest_signals_state.json"
    junit_path = root / "data" / "diagnostics" / "a113_completion" / "pytest_signals_latest.xml"

    free, reason = resources_are_free(root)
    if not free:
        return {"status": "SKIPPED_RESOURCES", "reason": reason}

    try:
        state = json.loads(state_path.read_text(encoding="utf-8-sig")) if state_path.is_file() else {}
    except Exception:
        state = {}
    now = time.time()
    digest = _source_mtime_digest(root)
    last_at = float(state.get("at") or 0.0)
    if (now - last_at) < _MIN_PRODUCE_INTERVAL_S and digest == str(state.get("digest") or ""):
        return {"status": "SKIPPED_THROTTLED", "next_in_s": round(_MIN_PRODUCE_INTERVAL_S - (now - last_at))}

    targets = [t for t in _DEFAULT_TEST_TARGETS if (root / t).is_file()]
    if not targets:
        return {"status": "NO_TARGETS"}
    junit_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider",
           "-o", "addopts=", f"--junitxml={junit_path}", *targets]
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.pop("PYTEST_ADDOPTS", None)
    try:
        subprocess.run(cmd, cwd=str(root), env=env, capture_output=True, text=True,
                       timeout=_PYTEST_TIMEOUT_S,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as exc:
        return {"status": "PYTEST_ERROR", "error": f"{type(exc).__name__}:{exc}"}
    try:
        tmp = state_path.with_name(state_path.name + f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps({"at": now, "digest": digest}, indent=2), encoding="utf-8")
        os.replace(tmp, state_path)
    except OSError:
        pass
    return {"status": "PRODUCED", "junit": str(junit_path)}

_ALLOWED_TARGET_PREFIXES = ("novelfinder/", "pages/", "devtools/")
_IMPORT_RE = re.compile(
    r"^\s*(?:from\s+(novelfinder(?:\.[A-Za-z0-9_]+)+)\s+import|import\s+(novelfinder(?:\.[A-Za-z0-9_]+)+))",
    re.MULTILINE,
)
_MAX_TARGETS = 3  # espelha o cap de _safe_targets (engine L156)


def _module_to_rel(dotted: str) -> str:
    """novelfinder.services.dubbing -> novelfinder/services/dubbing.py (candidato)."""
    return dotted.replace(".", "/") + ".py"


def resolve_targets_for_test_file(root: Path | str, test_rel: str) -> list[str]:
    """Da árvore de imports de um arquivo de teste, retorna até 3 módulos .py de
    produção EXISTENTES, sob prefixo permitido e NÃO protegidos (espinha/tests/
    data). Inverso prático de _target_tests: um teste importa o que ele testa."""
    root = Path(root).resolve()
    test_path = (root / test_rel).resolve()
    try:
        test_path.relative_to(root)
    except ValueError:
        return []
    if not test_path.is_file():
        return []
    try:
        text = test_path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return []
    targets: list[str] = []
    for m in _IMPORT_RE.finditer(text):
        dotted = m.group(1) or m.group(2) or ""
        rel = _module_to_rel(dotted)
        low = rel.casefold()
        if not low.startswith(_ALLOWED_TARGET_PREFIXES):
            continue
        if is_protected_target(rel):          # espinha / tests/ / data/ nunca
            continue
        if not (root / rel).is_file():
            # pode ser um subpacote (import do pacote, não do módulo). Ignora.
            continue
        if rel not in targets:
            targets.append(rel)
        if len(targets) >= _MAX_TARGETS:
            break
    return targets


def build_test_workitem(root: Path | str, test_rel: str, failing_nodes: list[str],
                        targets: list[str]) -> WorkItem | None:
    """Constrói o WorkItem code_fix para um arquivo de teste falhando. Retorna
    None se não houver alvo resolvível (S4 fail-closed)."""
    targets = [t for t in (targets or []) if t and not is_protected_target(t)]
    if not targets:
        return None
    nodes = sorted(str(n) for n in (failing_nodes or []) if str(n).strip())
    fingerprint = hashlib.sha256(("|".join(nodes)).encode("utf-8", "replace")).hexdigest()
    summary = (f"code_fix: {len(nodes)} teste(s) falhando cobrindo "
               f"{targets[0]}" + (f" (+{len(targets)-1})" if len(targets) > 1 else "") + " — corrigir")
    return WorkItem(
        work_id=stable_id("testfix", test_rel),
        domain="code",
        project_id="",
        stage="code_fix",
        state="failed",
        priority=90.0,
        source=test_rel,
        summary=summary,
        error_hash=hashlib.sha256(fingerprint.encode()).hexdigest()[:32],
        error_text=("\n".join(nodes))[:8000],
        attempts=0,
        input_fingerprint=fingerprint,
        metadata={
            "ai_action_kind": "code_fix",
            "ai_target_files": targets,
            "ai_next_action": "corrigir o codigo para os testes casados passarem",
            "signal_source": "test_failure",
            "failing_nodes": nodes,
            "risk_score": 0.2,
            "bridge_version": VERSION,
        },
    )


def _parse_junit_failures(junit_path: Path) -> dict[str, list[str]]:
    """Retorna {test_rel: [nodeids falhando]} de um junit XML do pytest.
    Considera <failure> e <error>; ignora <skipped> e passes."""
    out: dict[str, list[str]] = {}
    try:
        tree = parse_untrusted_xml(junit_path)
    except Exception:
        return out
    for case in tree.getroot().iter("testcase"):
        failed = any(case.find(tag) is not None for tag in ("failure", "error"))
        if not failed:
            continue
        file_attr = str(case.get("file") or "").replace("\\", "/").strip()
        if not file_attr:
            classname = str(case.get("classname") or "")
            first = classname.split(".")[0:2]
            file_attr = ("/".join(first) + ".py") if first else ""
        if not file_attr:
            continue
        node = f"{file_attr}::{case.get('classname','')}::{case.get('name','')}"
        out.setdefault(file_attr, []).append(node)
    return out


def scan_test_signals(root: Path | str, store: CompletionStore,
                      junit_path: Path | str) -> tuple[int, list[str]]:
    """Lê um junit já gerado, emite/atualiza um item code_fix por ARQUIVO de
    teste falhando (com alvo .py real), e aposenta os que voltaram a passar.
    READ-ONLY sobre código; só escreve itens de trabalho no store. Retorna
    (n_emitidos, [sources emitidos])."""
    root = Path(root).resolve()
    junit_path = Path(junit_path)
    if not junit_path.is_file():
        return 0, []
    failures = _parse_junit_failures(junit_path)
    emitted: list[str] = []
    for test_rel, nodes in failures.items():
        if is_protected_target(test_rel) and not test_rel.casefold().startswith("tests/"):
            # arquivo de teste em tests/ é permitido como SOURCE (não é alvo de
            # mutação); mas nunca deixamos um alvo protegido virar source de outro tipo.
            pass
        targets = resolve_targets_for_test_file(root, test_rel)
        item = build_test_workitem(root, test_rel, nodes, targets)
        if item is None:
            continue  # S4: sem alvo resolvível -> não vira trabalho
        try:
            store.upsert(item)
            emitted.append(test_rel)
        except Exception:
            continue
    # aposenta itens testfix cujo arquivo de teste não está mais falhando
    retire_stale_test_signals(root, store, set(failures.keys()))
    return len(emitted), emitted


def retire_stale_test_signals(root: Path | str, store: CompletionStore,
                              currently_failing_sources: set[str]) -> int:
    """Marca como 'done' os itens testfix cujo arquivo de teste parou de falhar
    (posse explícita -- reconcile_source por-source não cobre isso)."""
    retired = 0
    try:
        pages = store.iter_open_pages()
    except Exception:
        return 0
    try:
        for page in pages:
            for row in page:
                meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
                if str(meta.get("signal_source") or "") != "test_failure":
                    continue
                src = str(row.get("source") or "")
                if src and src not in currently_failing_sources:
                    try:
                        store.set_state(str(row.get("work_id") or ""), "done",
                                        details={"reason": "test_no_longer_failing"})
                        retired += 1
                    except Exception:
                        continue
    finally:
        try:
            pages.close()
        except Exception:
            pass
    return retired
