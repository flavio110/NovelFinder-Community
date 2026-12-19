"""Cliente do PaddleOCR real em ambiente isolado (selecao explicita).

O motor padrao do NovelFinder continua EasyOCR (+ RapidOCR/ONNX opcional,
historicamente chamado de "paddle" na interface legada).  Este modulo e a
alternativa opt-in: o PaddlePaddle roda num subprocesso com o Python de
``.venv_paddleocr`` (CPU), nunca importado no processo principal, para nao
disputar CUDA/dependencias com PyTorch/EasyOCR.  Sem o ambiente isolado a
selecao falha fechada com instrucao de instalacao -- sem fallback silencioso
para outro motor, porque quem selecionou PaddleOCR quer saber o que rodou.

Instalacao (uma vez, gratuita, ~centenas de MB):
``venv\\Scripts\\python.exe tools\\install_paddleocr_isolated.py``
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Sequence

DEFAULT_OCR_ENGINE = "easyocr"
PADDLEOCR_ENGINE = "paddleocr"
OCR_ENGINES = (DEFAULT_OCR_ENGINE, PADDLEOCR_ENGINE)

_ENV_PYTHON = "NOVELFINDER_PADDLEOCR_PYTHON"
_INSTALL_HINT = (
    "PaddleOCR selecionado, mas o ambiente isolado nao existe. Instale uma "
    "vez com: venv\\Scripts\\python.exe tools\\install_paddleocr_isolated.py "
    "(cria .venv_paddleocr com PaddlePaddle CPU + PaddleOCR, sem tocar no "
    "ambiente principal)."
)


def normalize_ocr_engine(value: Any) -> str:
    """Valida a selecao do motor; vazio/None = padrao (EasyOCR)."""
    engine = str(value or DEFAULT_OCR_ENGINE).strip().casefold()
    aliases = {"easy": DEFAULT_OCR_ENGINE, "easyocr+rapidocr": DEFAULT_OCR_ENGINE,
               "paddle": PADDLEOCR_ENGINE}
    engine = aliases.get(engine, engine)
    if engine not in OCR_ENGINES:
        raise ValueError(
            f"Motor OCR desconhecido: {value!r}. Use 'easyocr' (padrao) ou "
            "'paddleocr' (alternativo isolado)."
        )
    return engine


def paddle_language(languages: Sequence[str] | None) -> str:
    """Mapeia os perfis do NovelFinder para o ``lang`` do PaddleOCR.

    Chines (``ch``) tambem reconhece ingles; portugues usa o modelo latino
    ``pt``.  Prioridade: chines > portugues > japones > coreano > ingles.
    """
    values = [str(value).strip().casefold() for value in (languages or [])]
    if any(v in values for v in ("ch_tra", "zh_tw", "cht", "chinese_cht")):
        return "chinese_cht"
    if any(v in values for v in ("ch_sim", "ch", "zh", "zh_cn", "chinese")):
        return "ch"
    if any(v in values for v in ("pt", "pt_br", "portuguese")):
        return "pt"
    if any(v in values for v in ("ja", "japan", "japanese")):
        return "japan"
    if any(v in values for v in ("ko", "korean")):
        return "korean"
    return "en"


def project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def isolated_python(root: Path | None = None) -> Path:
    """Python do ambiente isolado (ou override explicito por variavel)."""
    override = os.environ.get(_ENV_PYTHON, "").strip()
    if override:
        return Path(override)
    base = (root or project_root()) / ".venv_paddleocr"
    if os.name == "nt":
        return base / "Scripts" / "python.exe"
    return base / "bin" / "python"


def paddleocr_available(root: Path | None = None) -> bool:
    return isolated_python(root).is_file()


def _parse_worker_stdout(stdout: str) -> dict:
    """Ultima linha JSON do stdout (o Paddle pode imprimir ruido antes)."""
    for line in reversed((stdout or "").splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict) and payload.get("schema") == 1:
            return payload
    raise RuntimeError("Worker do PaddleOCR nao devolveu JSON valido.")


def run_paddleocr_batch(
    image_paths: Sequence[str | Path],
    languages: Sequence[str] | None = None,
    *,
    runner: Callable[..., Any] = subprocess.run,
    python: Path | None = None,
    root: Path | None = None,
    timeout_seconds: float | None = None,
) -> list[dict]:
    """Reconhece um lote de imagens no subprocesso isolado (CPU).

    Retorna, na ordem de entrada, ``{"image", "texts", "detections",
    "confidence", "error"}`` por imagem.  Levanta ``RuntimeError`` se o
    ambiente isolado nao existir ou o worker falhar como um todo.
    """
    images = [str(path) for path in image_paths]
    if not images:
        return []
    interpreter = python or isolated_python(root)
    if not Path(interpreter).is_file():
        raise RuntimeError(_INSTALL_HINT)
    lang = paddle_language(languages)
    request = json.dumps({"lang": lang, "images": images}, ensure_ascii=False)
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    # O worker importa novelfinder.services.paddleocr_worker do projeto;
    # o PaddlePaddle vem do site-packages do ambiente isolado.
    env["PYTHONPATH"] = str(root or project_root())
    # Modelos baixados na primeira execucao ficam dentro do ambiente
    # isolado, nao no perfil do usuario nem no ambiente principal.
    env.setdefault(
        "PADDLE_PDX_CACHE_HOME",
        str((root or project_root()) / ".venv_paddleocr" / "paddlex_cache"),
    )
    # Base generosa: a primeira execucao por idioma baixa os modelos.
    timeout = timeout_seconds or max(420.0, 180.0 + 60.0 * len(images))
    try:
        completed = runner(
            [str(interpreter), "-m", "novelfinder.services.paddleocr_worker"],
            input=request, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout, env=env,
            cwd=str(root or project_root()),
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(
            f"PaddleOCR isolado excedeu {timeout:.0f}s para {len(images)} imagens."
        ) from exc
    payload = _parse_worker_stdout(getattr(completed, "stdout", "") or "")
    if payload.get("error"):
        raise RuntimeError(str(payload["error"]))
    if getattr(completed, "returncode", 0):
        stderr = str(getattr(completed, "stderr", "") or "")[-800:]
        raise RuntimeError(f"Worker do PaddleOCR falhou: {stderr}")
    by_image = {str(row.get("image")): row for row in payload.get("results") or []}
    output: list[dict] = []
    for image in images:
        row = by_image.get(image) or {}
        detections = [
            {"text": str(item.get("text") or "").strip(),
             "confidence": float(item.get("confidence") or 0.0),
             "bbox": item.get("bbox") or []}
            for item in row.get("detections") or []
            if str(item.get("text") or "").strip()
        ]
        confidences = [item["confidence"] for item in detections]
        output.append({
            "image": image,
            "texts": [item["text"] for item in detections],
            "detections": detections,
            "confidence": round(sum(confidences) / len(confidences), 4)
            if confidences else 0.0,
            "error": str(row.get("error") or ""),
            "lang": lang,
        })
    return output


def main(argv: list[str] | None = None) -> int:
    """Diagnostico rapido: ``python -m novelfinder.services.paddleocr_engine``."""
    del argv
    interpreter = isolated_python()
    print(f"motor padrao: {DEFAULT_OCR_ENGINE} (PaddleOCR e opt-in)")
    print(f"python isolado: {interpreter} "
          f"({'presente' if interpreter.is_file() else 'ausente'})")
    if not interpreter.is_file():
        print(_INSTALL_HINT)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
