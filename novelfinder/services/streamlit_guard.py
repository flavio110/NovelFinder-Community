from __future__ import annotations
from novelfinder.core.config import derive_project_root

import argparse
import os
from pathlib import Path
import subprocess
import sys
from datetime import datetime

GUARD_VERSION = "0.9.11.4-r7.2.3.33+REV22"
# Compatibilidade historica: LOG_INICIALIZACAO_NOVELFINDER.txt foi substituido por logs exclusivos por PID.

def _stamp() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def _safe_log(root: Path):
    log_dir = root / "logs" / "startup"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        path = log_dir / f"streamlit_guard_{os.getpid()}.log"
        return path, path.open("a", encoding="utf-8", errors="replace")
    except OSError:
        return None, None

def run(project_root: Path, port: int = 8501) -> int:
    root = project_root.resolve()
    app_path = root / "app.py"
    log_path, log = _safe_log(root)

    def emit(text: str) -> None:
        line = f"[{_stamp()}] {text}"
        print(line, flush=True)
        if log is not None:
            try:
                log.write(line + "\n"); log.flush()
            except OSError:
                pass

    emit(f"StreamlitGuard {GUARD_VERSION} iniciando em {root}")
    emit(f"Python={sys.executable}")
    if log_path:
        emit(f"Log exclusivo={log_path}")
    if not app_path.is_file():
        emit("FALHA: app.py nao encontrado")
        if log: log.close()
        return 20
    command = [sys.executable, "-m", "streamlit", "run", "app.py", "--server.port", str(port), "--server.fileWatcherType", "none"]
    emit("COMANDO: " + " ".join(command))
    env = os.environ.copy()
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    try:
        process = subprocess.Popen(command, cwd=str(root), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", bufsize=1)
    except Exception as exc:
        emit(f"FALHA AO INICIAR STREAMLIT: {type(exc).__name__}: {exc}")
        if log: log.close()
        return 21
    assert process.stdout is not None
    pending_reset_trace: list[str] = []
    reset_trace_active = False
    for raw in process.stdout:
        text = raw.rstrip("\r\n")
        if text.startswith("Exception in callback _ProactorBasePipeTransport._call_connection_lost"):
            reset_trace_active = True
            pending_reset_trace = [text]
            continue
        if reset_trace_active:
            pending_reset_trace.append(text)
            if text.startswith("ConnectionResetError:"):
                if "[WinError 10054]" in text:
                    emit("AVISO SILENCIADO: navegador reiniciou uma conexão (WinError 10054); servidor continua ativo.")
                else:
                    for buffered in pending_reset_trace:
                        print(buffered, flush=True)
                        if log is not None:
                            try:
                                log.write(buffered + "\n"); log.flush()
                            except OSError:
                                pass
                reset_trace_active = False
                pending_reset_trace = []
            elif len(pending_reset_trace) > 30:
                for buffered in pending_reset_trace:
                    print(buffered, flush=True)
                reset_trace_active = False
                pending_reset_trace = []
            continue
        print(text, flush=True)
        if log is not None:
            try:
                log.write(text + "\n"); log.flush()
            except OSError:
                pass
    if pending_reset_trace:
        for buffered in pending_reset_trace:
            print(buffered, flush=True)
    code = int(process.wait())
    emit(f"Streamlit terminou com codigo {code}")
    if log: log.close()
    return code

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inicia Streamlit com log exclusivo e console visivel")
    parser.add_argument("project_root", nargs="?", default=str(derive_project_root()))
    parser.add_argument("--port", type=int, default=8501)
    args = parser.parse_args(argv)
    return run(Path(args.project_root), args.port)

if __name__ == "__main__":
    raise SystemExit(main())
