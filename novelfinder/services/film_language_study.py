"""Build quarantined film-subtitle study candidates; never train or approve them."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from novelfinder.services.safe_io import atomic_write_json

_TIMING = re.compile(r"^(\d\d:\d\d:\d\d[,\.]\d{3})\s*-{1,2}>\s*\d\d:\d\d:\d\d(?:[,\.]\d{3})?$")


def _cues(path: Path) -> dict[str, str]:
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    cues: dict[str, str] = {}
    index = 0
    while index < len(lines):
        match = _TIMING.match(lines[index].strip())
        if not match:
            index += 1
            continue
        key = match.group(1).replace(".", ",")
        index += 1
        spoken_lines = []
        while index < len(lines):
            line = lines[index].strip()
            if _TIMING.match(line):
                break
            if line.isdecimal():
                following = index + 1
                while following < len(lines) and not lines[following].strip():
                    following += 1
                if following < len(lines) and _TIMING.match(lines[following].strip()):
                    break
            if line:
                spoken_lines.append(re.sub(r"<[^>]*>", "", line))
            index += 1
        spoken = " ".join(spoken_lines).strip()
        if key and spoken and key not in cues:
            cues[key] = spoken[:1000]
    return cues


def prepare_open_film_study(directory: str | Path) -> dict:
    """Use locally downloaded subtitles only, with explicit study-only provenance."""
    folder = Path(directory)
    sources = {"en": "TOS-en.srt", "pt-BR": "TOS-PT-BR.srt", "zh": "TOS-CH.srt"}
    cues = {}
    hashes = {}
    for language, filename in sources.items():
        path = folder / filename
        if not path.is_file():
            raise FileNotFoundError(str(path))
        hashes[language] = hashlib.sha256(path.read_bytes()).hexdigest()
        cues[language] = _cues(path)
    shared = sorted(set.intersection(*(set(x) for x in cues.values())))
    rows = [
        {"timestamp": stamp, "en": cues["en"][stamp], "pt-BR": cues["pt-BR"][stamp], "zh": cues["zh"][stamp],
         "verification": "unverified_parallel_subtitles", "approved": False}
        for stamp in shared
    ]
    payload = {
        "title": "Tears of Steel", "publisher": "Blender Foundation",
        "source_url": "https://download.blender.org/demo/movies/ToS/subtitles/",
        "license": "CC BY 3.0 (confirm attribution requirements before reuse)",
        "purpose": "language_study_candidates_only",
        "teacher_verified": False, "model_training_performed": False,
        "automatic_translation_promotion": False, "human_review_required": True,
        "source_sha256": hashes, "cues_by_language": {k: len(v) for k, v in cues.items()},
        "aligned_count": len(rows), "candidates": rows,
    }
    output = folder / "study_candidates.json"
    try:
        atomic_write_json(output, payload)
    except PermissionError:
        # Do not delete/overwrite a file held open by another Windows process.
        # Keep the prior study intact and save the refreshed draft separately.
        output = folder / "study_candidates.revised.json"
        atomic_write_json(output, payload)
    return {"output": str(output), "aligned_count": len(rows),
            "cues_by_language": payload["cues_by_language"], "promoted": 0}
