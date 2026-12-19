from __future__ import annotations

from novelfinder.services.rapid_ocr import (
    rapid_available,
    recognize_with_rapid,
)


def paddle_available() -> bool:
    """Compatibilidade com a interface da v0.8."""
    return rapid_available()


def recognize_with_paddle(
    image_path: str,
    *,
    language: str = "ch",
    device: str = "cpu",
) -> list[str]:
    del device
    return recognize_with_rapid(
        image_path,
        language=language,
    )
