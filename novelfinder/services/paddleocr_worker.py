"""Worker do PaddleOCR real; roda SOMENTE dentro do ambiente isolado.

Este modulo e importado pelo processo principal apenas para testes das
funcoes puras de parsing: o import de ``paddleocr``/``paddle`` acontece
preguicosamente dentro de :func:`build_engine`, que so e chamada quando o
modulo roda como ``__main__`` no Python de ``.venv_paddleocr``.  Assim o
PaddlePaddle nunca entra no processo principal (sem briga de CUDA/deps com
PyTorch/EasyOCR) e a selecao do motor continua explicita e nao-padrao.

Protocolo: JSON no stdin ``{"lang": "ch", "images": ["a.png", ...]}`` e uma
unica linha JSON no stdout ``{"schema": 1, "lang": ..., "results": [...]}``.
Logs do Paddle/PaddleX vao para stderr ou linhas nao-JSON, ignoradas pelo
cliente.
"""
from __future__ import annotations

import json
import sys
from typing import Any


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _points(box: Any) -> list[list[float]]:
    points: list[list[float]] = []
    if isinstance(box, (list, tuple)):
        # Caixa [x_min, y_min, x_max, y_max] (rec_boxes do PaddleX).
        if len(box) == 4 and all(isinstance(v, (int, float)) for v in box):
            x0, y0, x1, y1 = (float(v) for v in box)
            return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
        for point in box:
            if isinstance(point, (list, tuple)) and len(point) >= 2:
                points.append([_as_float(point[0]), _as_float(point[1])])
            elif hasattr(point, "tolist"):
                points.extend(_points(point.tolist()))
    elif hasattr(box, "tolist"):
        return _points(box.tolist())
    return points


def _detections_from_mapping(payload: dict) -> list[dict]:
    """Formato 3.x/PaddleX: rec_texts + rec_scores + rec_polys/rec_boxes."""
    texts = payload.get("rec_texts") or payload.get("texts") or []
    scores = payload.get("rec_scores") or payload.get("scores") or []
    polys = (
        payload.get("rec_polys")
        or payload.get("dt_polys")
        or payload.get("rec_boxes")
        or payload.get("boxes")
        or []
    )
    if hasattr(texts, "tolist"):
        texts = texts.tolist()
    if hasattr(scores, "tolist"):
        scores = scores.tolist()
    if hasattr(polys, "tolist"):
        polys = polys.tolist()
    detections: list[dict] = []
    for index, text in enumerate(texts or []):
        clean = str(text or "").strip()
        if not clean:
            continue
        score = scores[index] if index < len(scores or []) else 0.0
        box = polys[index] if index < len(polys or []) else []
        detections.append(
            {"text": clean, "confidence": round(_as_float(score), 4),
             "bbox": _points(box)}
        )
    return detections


def parse_paddle_result(result: Any) -> list[dict]:
    """Normaliza resultados 3.x (predict) e 2.x (ocr) para deteccoes.

    Retorna ``[{"text": str, "confidence": float, "bbox": [[x, y], ...]}]``.
    Nao importa paddleocr; aceita dicts, objetos com ``json``/atributos e as
    listas aninhadas do formato legado.
    """
    if result is None:
        return []
    # Objeto de resultado do PaddleX: .json e dict ou {"res": {...}}.
    payload = getattr(result, "json", None)
    if isinstance(payload, dict):
        inner = payload.get("res") if isinstance(payload.get("res"), dict) else payload
        return _detections_from_mapping(inner)
    if isinstance(result, dict):
        inner = result.get("res") if isinstance(result.get("res"), dict) else result
        return _detections_from_mapping(inner)
    if hasattr(result, "rec_texts"):
        return _detections_from_mapping(
            {"rec_texts": result.rec_texts,
             "rec_scores": getattr(result, "rec_scores", []),
             "rec_polys": getattr(result, "rec_polys", [])}
        )
    if isinstance(result, (list, tuple)):
        # predict() devolve uma lista com um resultado por imagem.
        if len(result) == 1 and not _looks_like_legacy_line(result[0]):
            return parse_paddle_result(result[0])
        detections: list[dict] = []
        for item in result:
            if item is None:
                continue
            if _looks_like_legacy_line(item):
                box, pair = item[0], item[1]
                text = str(pair[0] or "").strip()
                if text:
                    detections.append(
                        {"text": text,
                         "confidence": round(_as_float(pair[1]), 4),
                         "bbox": _points(box)}
                    )
            else:
                detections.extend(parse_paddle_result(item))
        return detections
    return []


def _looks_like_legacy_line(item: Any) -> bool:
    """Linha 2.x: ``[caixa, (texto, confianca)]``."""
    return (
        isinstance(item, (list, tuple))
        and len(item) >= 2
        and isinstance(item[1], (list, tuple))
        and len(item[1]) >= 2
        and isinstance(item[1][0], str)
    )


def build_engine(lang: str):
    """Constroi o PaddleOCR (CPU) aceitando as assinaturas 3.x e 2.x."""
    from paddleocr import PaddleOCR

    attempts = (
        # 3.x: sem orientacao de documento/unwarping/linha (frames de video).
        # enable_mkldnn=False: o oneDNN do paddlepaddle 3.3 quebra
        # (ConvertPirAttribute2RuntimeAttribute) em alguns modelos.
        {"lang": lang, "device": "cpu", "enable_mkldnn": False,
         "use_doc_orientation_classify": False,
         "use_doc_unwarping": False,
         "use_textline_orientation": False},
        {"lang": lang, "use_angle_cls": False, "use_gpu": False,
         "show_log": False},
        {"lang": lang},
    )
    last_error: Exception | None = None
    for kwargs in attempts:
        try:
            return PaddleOCR(**kwargs)
        except TypeError as exc:  # assinatura de outra versao
            last_error = exc
    raise RuntimeError(f"PaddleOCR nao aceitou nenhuma assinatura conhecida: {last_error}")


def recognize_images(engine: Any, images: list[str]) -> list[dict]:
    results: list[dict] = []
    for image in images:
        try:
            if hasattr(engine, "predict"):
                raw = engine.predict(image)
            else:  # 2.x
                raw = engine.ocr(image, cls=False)
            detections = parse_paddle_result(raw)
            results.append({"image": image, "detections": detections, "error": ""})
        except Exception as exc:  # noqa: BLE001 - erro por imagem, nao do lote
            results.append({"image": image, "detections": [],
                            "error": str(exc)[:800]})
    return results


def main(stdin=None, stdout=None) -> int:
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    try:
        request = json.loads(stdin.read() or "{}")
    except json.JSONDecodeError as exc:
        print(json.dumps({"schema": 1, "error": f"pedido invalido: {exc}"}),
              file=stdout)
        return 2
    lang = str(request.get("lang") or "ch")
    images = [str(path) for path in request.get("images") or []]
    try:
        engine = build_engine(lang)
    except Exception as exc:  # noqa: BLE001 - fail-closed com motivo claro
        print(json.dumps({"schema": 1, "lang": lang,
                          "error": f"PaddleOCR indisponivel no ambiente isolado: {exc}"[:800]},
                         ensure_ascii=False), file=stdout)
        return 2
    payload = {"schema": 1, "lang": lang,
               "results": recognize_images(engine, images)}
    print(json.dumps(payload, ensure_ascii=False), file=stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
