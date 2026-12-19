"""Books completeness gate over existing manifests and checkpoint contracts."""
from __future__ import annotations
import hashlib
from pathlib import Path
from typing import Any

VERSION = "books-gate-1"

def write_books_manifest(path: Path | str, manifest: dict[str, Any]) -> dict[str, Any]:
    """Persist only a validated manifest through NovelFinder atomic IO."""
    decision = validate_book_manifest(manifest)
    if not decision["ready_for_translation"]:
        raise RuntimeError("BOOKS_MANIFEST_REJECTED: " + "; ".join(decision["errors"]))
    from novelfinder.services.safe_io import atomic_write_json
    payload = dict(manifest)
    payload["completeness"] = decision
    payload["manifest_version"] = VERSION
    atomic_write_json(Path(path), payload)
    return decision

def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()

def validate_book_manifest(manifest: dict[str, Any]) -> dict[str, Any]:
    """Return a fail-closed decision; does not fetch, translate, or export."""
    errors: list[str] = []
    chapters = manifest.get("chapters")
    required = manifest.get("required_chapters")
    if not isinstance(chapters, list) or not chapters:
        errors.append("chapters_missing")
        chapters = []
    numbers = []
    text_hashes: dict[str, int] = {}
    for chapter in chapters:
        if not isinstance(chapter, dict):
            errors.append("chapter_not_object")
            continue
        number = chapter.get("chapter_number")
        if not isinstance(number, int) or number <= 0:
            errors.append("chapter_number_invalid")
        else:
            numbers.append(number)
        text = str(chapter.get("text") or "")
        if not text.strip():
            errors.append(f"chapter_{number}_text_missing")
        if chapter.get("truncated") is True or chapter.get("blocked") is True:
            errors.append(f"chapter_{number}_not_complete")
        content_hash = str(chapter.get("text_sha256") or "")
        if not content_hash and text.strip():
            content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
        if content_hash:
            text_hashes[content_hash] = text_hashes.get(content_hash, 0) + 1
        path = chapter.get("text_path")
        expected = str(chapter.get("text_sha256") or "")
        if path and expected:
            file_path = Path(str(path))
            if not file_path.is_file() or _sha256(file_path) != expected:
                errors.append(f"chapter_{number}_hash_mismatch")
    if len(numbers) != len(set(numbers)):
        errors.append("duplicate_chapter_numbers")
    if numbers and numbers != sorted(numbers):
        errors.append("chapters_out_of_order")
    duplicate_texts = sum(count - 1 for count in text_hashes.values() if count > 1)
    if duplicate_texts:
        errors.append(f"duplicate_chapter_texts:{duplicate_texts}")
    required_set = set(int(x) for x in required if str(x).isdigit()) if isinstance(required, list) else set()
    if required_set and not set(numbers):
        errors.append("chapter_sequence_empty")
    if required_set:
        expected_order = sorted(required_set)
        actual_required = [n for n in numbers if n in required_set]
        if actual_required != expected_order:
            errors.append("required_chapter_order_mismatch")
    if isinstance(required, list):
        missing = sorted(set(int(x) for x in required if str(x).isdigit()) - set(numbers))
        if missing:
            errors.append("required_chapters_missing:" + ",".join(map(str, missing)))
    if not manifest.get("license_authorized"):
        errors.append("authorization_required")
    return {"version": VERSION, "ready_for_translation": not errors,
            "chapter_count": len(chapters), "unique_chapters": len(set(numbers)),
            "errors": errors}
