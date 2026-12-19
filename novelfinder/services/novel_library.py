"""Local Novel library over the existing Books manifest, validation and export APIs."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import importlib.util
import itertools
import json
from pathlib import Path
import shutil
from typing import Any
import uuid

MAX_MANIFEST_BYTES = 16 * 1024 * 1024
MAX_CHAPTER_BYTES = 2 * 1024 * 1024
MAX_AUDIT_BYTES = 64 * 1024 * 1024
MAX_BOOKS = 128
MAX_CHAPTERS = 5000
LANGUAGES = frozenset({"zh-CN", "en-US", "pt-BR"})
EXPORT_RECEIPT_VERSION = "books-export-edition-1"


def available_export_formats() -> tuple[str, ...]:
    """Only formats whose existing exporter can run in this installation."""
    formats = ["txt", "docx", "epub"]
    if importlib.util.find_spec("reportlab") is not None:
        formats.insert(2, "pdf")
    return tuple(formats)


def _raw(path: Path, limit: int = MAX_MANIFEST_BYTES) -> bytes:
    if not path.is_file() or path.stat().st_size > limit:
        raise ValueError("Arquivo ausente ou acima do limite de leitura.")
    with path.open("rb") as source:
        raw = source.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Arquivo acima do limite de leitura.")
    return raw


def _json(path: Path, limit: int = MAX_MANIFEST_BYTES) -> dict[str, Any]:
    value = json.loads(_raw(path, limit).decode("utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError("O livro precisa ser um objeto JSON.")
    return value


def _fingerprint(value: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def resolve_book(data_dir: Path | str, reference: str) -> Path:
    root = Path(data_dir).resolve()
    relative = Path(str(reference))
    if relative.is_absolute() or ".." in relative.parts or ":" in str(relative):
        raise ValueError("Referência de livro inválida.")
    book = (root / relative).resolve()
    if not book.is_relative_to(root) or book == root or not (book / "manifest.json").is_file():
        raise ValueError("Livro não encontrado nesta biblioteca.")
    if not (book / "manifest.json").resolve().is_relative_to(book):
        raise ValueError("Manifesto fora da pasta do livro.")
    return book


def _shape(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    chapters = manifest.get("chapters")
    if not isinstance(chapters, list) or not 1 <= len(chapters) <= MAX_CHAPTERS:
        raise ValueError("O livro precisa ter de 1 a 5.000 capítulos.")
    for chapter in chapters:
        if not isinstance(chapter, dict) or type(chapter.get("chapter_number")) is not int or chapter["chapter_number"] <= 0:
            raise ValueError("Número de capítulo inválido.")
        if not isinstance(chapter.get("text"), str) or len(chapter["text"].encode("utf-8")) > MAX_CHAPTER_BYTES:
            raise ValueError("Texto de capítulo inválido ou maior que 2 MiB.")
    if len({c["chapter_number"] for c in chapters}) != len(chapters):
        raise ValueError("Há números de capítulos repetidos.")
    return chapters


def list_books(data_dir: Path | str) -> list[dict[str, Any]]:
    """Bounded directory metadata; rendering never creates a store or scans media."""
    root = Path(data_dir).resolve()
    if not root.is_dir():
        return []
    patterns = ("books/*/manifest.json", "novels/*/manifest.json", "library/books/*/manifest.json",
                "analyses/*/books/manifest.json", "analyses/*/books/*/manifest.json")
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for pattern in patterns:
        prefix = root / pattern.split("*", 1)[0]
        if not prefix.resolve().is_relative_to(root):
            continue
        for manifest in itertools.islice(root.glob(pattern), MAX_BOOKS + 1):
            try:
                book = manifest.parent.resolve()
                if not book.is_relative_to(root) or str(book) in seen or not manifest.is_file() or not manifest.resolve().is_relative_to(book):
                    continue
                seen.add(str(book))
                summary_path = book / "book_summary.json"
                try:
                    summary = _json(summary_path, 64 * 1024) if summary_path.is_file() and summary_path.resolve().is_relative_to(book) else {}
                except (OSError, ValueError, UnicodeError):
                    summary = {}
                rows.append({
                    "reference": book.relative_to(root).as_posix(),
                    "title": str(summary.get("title") or book.name)[:180],
                    "source_language": str(summary.get("source_language") or ""),
                    "chapter_count": summary.get("chapter_count"),
                    "manifest_bytes": manifest.stat().st_size,
                })
                if len(rows) >= MAX_BOOKS:
                    return sorted(rows, key=lambda item: item["title"].casefold())
            except (OSError, ValueError, UnicodeError):
                continue
    return sorted(rows, key=lambda item: item["title"].casefold())


def read_book(data_dir: Path | str, reference: str) -> dict[str, Any]:
    book = resolve_book(data_dir, reference)
    manifest_path = book / "manifest.json"
    raw = _raw(manifest_path)
    manifest = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(manifest, dict):
        raise ValueError("Manifesto inválido.")
    chapters = _shape(manifest)
    return {"reference": reference, "directory": str(book), "manifest": manifest,
            "manifest_sha256": hashlib.sha256(raw).hexdigest(),
            "title": str(manifest.get("title") or manifest.get("book_title") or book.name),
            "source_language": str(manifest.get("source_language") or "zh-CN"),
            "chapter_count": len(chapters)}


def _bounded_inputs(book: Path, manifest: dict[str, Any]) -> None:
    total = 0
    for chapter in _shape(manifest):
        paths = [book / "translation_pt-BR" / f"chapter_{chapter['chapter_number']}.json"]
        if chapter.get("text_path"):
            path = Path(str(chapter["text_path"])).resolve()
            # Existing validators read this literal path. Never let an imported
            # manifest turn a validator into a reader of unrelated local files.
            if not path.is_relative_to(book.resolve()):
                raise ValueError("Um capítulo aponta para fora da pasta do livro.")
            paths.append(path)
        for path in paths:
            resolved = path.resolve()
            if not resolved.is_relative_to(book.resolve()):
                raise ValueError("Arquivo de capítulo fora da pasta do livro.")
            if resolved.is_file():
                size = resolved.stat().st_size
                if size > MAX_CHAPTER_BYTES:
                    raise ValueError("Um arquivo de capítulo excede 2 MiB.")
                total += size
    if total > MAX_AUDIT_BYTES:
        raise ValueError("Os arquivos excedem o orçamento de 64 MiB desta tela.")


def validate_saved_book(data_dir: Path | str, reference: str) -> dict[str, Any]:
    from .books_translation_validation import audit_translations
    snapshot = read_book(data_dir, reference)
    book = Path(snapshot["directory"])
    _bounded_inputs(book, snapshot["manifest"])
    report = audit_translations(book, snapshot["manifest"])
    report["manifest_sha256"] = snapshot["manifest_sha256"]
    if hashlib.sha256((book / "manifest.json").read_bytes()).hexdigest() != snapshot["manifest_sha256"]:
        raise ValueError("O livro mudou durante a validação; repita a leitura.")
    return report


def import_book(data_dir: Path | str, raw: bytes, *, source_language: str | None = None) -> dict[str, Any]:
    """Explicit import only. Re-import is idempotent and never replaces a chapter."""
    from .books_completeness_gate import write_books_manifest, validate_book_manifest
    from .books_translation_validation import source_issues
    from .safe_io import atomic_write_bytes, atomic_write_json
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_MANIFEST_BYTES:
        raise ValueError("O arquivo deve ter até 16 MiB.")
    value = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError("Formato de livro inválido.")
    language = str(value.get("source_language") or source_language or "")
    if language not in LANGUAGES:
        raise ValueError("Informe o idioma original: zh-CN, en-US ou pt-BR.")
    if value.get("license_authorized") is not True:
        raise ValueError("O arquivo não contém a autorização exigida pelo manifesto de livros.")
    chapters = _shape(value)
    copied: list[dict[str, Any]] = []
    for chapter in chapters:
        if chapter.get("text_path"):
            raise ValueError("Importe o texto no próprio JSON; referências a arquivos externos não são aceitas.")
        if source_issues(chapter):
            raise ValueError(f"Capítulo {chapter['chapter_number']} recusado: " + ", ".join(source_issues(chapter)))
        item = dict(chapter)
        item["text_sha256"] = hashlib.sha256(item["text"].encode("utf-8")).hexdigest()
        copied.append(item)
    manifest = {key: value[key] for key in (
        "title", "book_title", "author", "source_url", "required_chapters", "genre", "audience",
        "premise", "synopsis", "world_notes", "character_notes", "outline", "research_notes",
        "authorization_basis", "authoring_project_id", "source_collection",
    ) if key in value}
    manifest.update(source_language=language, license_authorized=True, chapters=copied)
    decision = validate_book_manifest(manifest)
    if not decision["ready_for_translation"]:
        raise ValueError("Livro recusado: " + "; ".join(decision["errors"]))
    digest = _fingerprint(manifest)
    root = Path(data_dir).resolve()
    shelf = root / "books"
    if not shelf.resolve().is_relative_to(root):
        raise ValueError("Destino da biblioteca inválido.")
    destination = shelf / ("book_" + digest[:20])
    if not destination.resolve().is_relative_to(root):
        raise ValueError("Destino fora da biblioteca.")
    if destination.exists():
        if not (destination / "manifest.json").resolve().is_relative_to(destination.resolve()):
            raise ValueError("Manifesto existente fora da pasta do livro.")
        existing = _json(destination / "manifest.json")
        canonical = {key: val for key, val in existing.items() if key not in {"completeness", "manifest_version"}}
        if _fingerprint(canonical) != digest:
            raise ValueError("Conflito de identidade; o livro existente foi preservado.")
        return {"created": False, "reference": destination.relative_to(root).as_posix(), "manifest_fingerprint": digest}
    shelf.mkdir(parents=True, exist_ok=True)
    staging = shelf / (".importing_" + uuid.uuid4().hex)
    staging.mkdir()
    try:
        write_books_manifest(staging / "manifest.json", manifest)
        atomic_write_bytes(staging / "import.source.json", raw)
        atomic_write_json(staging / "book_summary.json", {
            "title": str(manifest.get("title") or manifest.get("book_title") or destination.name)[:180],
            "source_language": language, "chapter_count": len(chapters),
            "manifest_fingerprint": digest, "imported_utc": datetime.now(timezone.utc).isoformat(),
            "import_sha256": hashlib.sha256(raw).hexdigest(),
        })
        # Rename cannot replace an existing directory on Windows.
        staging.rename(destination)
    except BaseException:
        if staging.exists():
            shutil.rmtree(staging)
        raise
    return {"created": True, "reference": destination.relative_to(root).as_posix(), "manifest_fingerprint": digest}


def export_book(data_dir: Path | str, reference: str, kind: str, *, original: bool, partial: bool = False) -> dict[str, Any]:
    from .atomic_state_io import named_file_lock
    book = resolve_book(data_dir, reference)
    key = "books_translation_" + hashlib.sha256(str(book).encode()).hexdigest()
    # Same lock as translate_book: do not export across a chapter repair.
    with named_file_lock(key, timeout=0):
        return _export_book_locked(data_dir, reference, kind, original=original, partial=partial)


def _export_selection(snapshot: dict[str, Any], kind: str, *, original: bool, partial: bool) -> tuple[dict[str, Any], dict[str, Any]]:
    """Identity of the text actually selected by the current native gates."""
    from .books_exports import original_export_content, translated_export_content, original_language
    book = Path(snapshot["directory"])
    _bounded_inputs(book, snapshot["manifest"])
    header, chapters, audit = (original_export_content(book) if original
                               else translated_export_content(book, partial=partial))
    language = original_language(book) if original else "pt-BR"
    identity = {
        "version": EXPORT_RECEIPT_VERSION, "manifest_sha256": snapshot["manifest_sha256"],
        "format": kind, "original": original, "partial": partial, "language": language,
        "header_sha256": hashlib.sha256(header.encode("utf-8")).hexdigest(),
        # Hash the exact export text, not only the validator's stripped text.
        "chapters": [{"number": chapter["number"],
                      "text_sha256": hashlib.sha256(chapter["text"].encode("utf-8")).hexdigest()}
                     for chapter in chapters],
        "pending_chapters": audit["pending_chapters"],
    }
    validation = {"language": language, "original": original, "partial": partial,
                  "pending_chapters": audit["pending_chapters"],
                  "chapter_text_hashes": {str(chapter["number"]): chapter["sha256"] for chapter in chapters}}
    if kind == "epub":
        validation["validated"] = True
    else:
        validation["chapters"] = [chapter["number"] for chapter in chapters]
    return identity, validation


def _export_artifact(book: Path, relative_path: str) -> Path:
    relative = Path(relative_path)
    if relative.is_absolute() or ".." in relative.parts or ":" in str(relative):
        raise ValueError("Edição exportada inválida.")
    path = (book / relative).resolve()
    if not path.is_relative_to(book / "exports"):
        raise ValueError("Edição exportada fora da pasta de exportações.")
    return path


def _reuse_export(book: Path, reference: str, receipt_path: Path, identity: dict[str, Any], validation: dict[str, Any]) -> dict[str, Any] | None:
    """A receipt is a cache hint; verify its immutable edition and sidecar."""
    try:
        if not receipt_path.resolve().is_relative_to(book / "exports"):
            return None
        receipt = _json(receipt_path)
        if receipt.get("version") != EXPORT_RECEIPT_VERSION or receipt.get("identity") != identity:
            return None
        relative_path = str(receipt["relative_path"])
        path = _export_artifact(book, relative_path)
        expected_name = (f"book.original.{identity['language']}.{identity['format']}" if identity["original"]
                         else f"book.pt-BR.partial.{identity['format']}" if identity["partial"]
                         else f"book.{identity['format']}")
        if path.name != expected_name:
            return None
        edition_receipt = path.parent / "export.receipt.json"
        sidecar = path.with_suffix(path.suffix + ".validation.json")
        if (not edition_receipt.resolve().is_relative_to(book / "exports")
                or not sidecar.resolve().is_relative_to(book / "exports")
                or _json(edition_receipt) != receipt):
            return None
        raw, sidecar_raw = _raw(path, MAX_AUDIT_BYTES), _raw(sidecar)
        if (len(raw) != receipt.get("bytes") or hashlib.sha256(raw).hexdigest() != receipt.get("sha256")
                or len(sidecar_raw) != receipt.get("validation_bytes")
                or hashlib.sha256(sidecar_raw).hexdigest() != receipt.get("validation_sha256")):
            return None
        metadata = json.loads(sidecar_raw.decode("utf-8-sig"))
        if not isinstance(metadata, dict) or any(metadata.get(key) != value for key, value in validation.items()):
            return None
        return {"reference": reference, "relative_path": relative_path, "filename": path.name,
                "bytes": len(raw), "sha256": receipt["sha256"], "original": identity["original"],
                "partial": identity["partial"], "reused": True}
    except (OSError, ValueError, TypeError, KeyError, UnicodeError):
        return None


def _export_book_locked(data_dir: Path | str, reference: str, kind: str, *, original: bool, partial: bool = False) -> dict[str, Any]:
    """Reuse an intact identical edition, preserving all distinct or altered files."""
    from .books_exports import export_translated_book
    from .books_epub import export_translated_epub
    from .safe_io import atomic_write_json
    if kind not in {"txt", "docx", "pdf", "epub"}:
        raise ValueError("Formato não suportado.")
    if kind not in available_export_formats():
        raise ValueError("PDF indisponível nesta instalação: a dependência reportlab está ausente.")
    partial = bool(partial and not original)
    snapshot = read_book(data_dir, reference)
    book = Path(snapshot["directory"])
    # Revalidate before reading a receipt, so cached output cannot bypass a
    # current source, authorization or translation rejection.
    identity, validation = _export_selection(snapshot, kind, original=original, partial=partial)
    exports = book / "exports"
    if not exports.resolve().is_relative_to(book):
        raise ValueError("Destino de exportação inválido.")
    receipt_path = exports / ("edition_" + _fingerprint(identity) + ".json")
    reused = _reuse_export(book, reference, receipt_path, identity, validation)
    if reused is not None:
        current, current_validation = _export_selection(read_book(data_dir, reference), kind, original=original, partial=partial)
        if current != identity or current_validation != validation:
            raise ValueError("O livro mudou durante a exportação; repita a leitura.")
        return reused
    export_dir = exports / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "_" + uuid.uuid4().hex[:8])
    export_dir.mkdir(parents=True, exist_ok=False)
    writer = export_translated_epub if kind == "epub" else export_translated_book
    args = {} if kind == "epub" else {"kind": kind}
    try:
        path = writer(book, **args, original=original, partial=partial, output_directory=export_dir)
        relative_path = path.relative_to(book).as_posix()
        if _export_artifact(book, relative_path).parent != export_dir:
            raise ValueError("O exportador devolveu uma edição fora do destino esperado.")
        current, current_validation = _export_selection(read_book(data_dir, reference), kind, original=original, partial=partial)
        if current != identity or current_validation != validation:
            raise ValueError("O livro mudou durante a exportação; a edição não foi liberada.")
        if path.stat().st_size > MAX_AUDIT_BYTES:
            raise ValueError("A edição excede o limite de download de 64 MiB.")
        raw = _raw(path, MAX_AUDIT_BYTES)
        sidecar = path.with_suffix(path.suffix + ".validation.json")
        if not sidecar.resolve().is_relative_to(export_dir):
            raise ValueError("Validação da edição fora do destino esperado.")
        sidecar_raw = _raw(sidecar)
        metadata = json.loads(sidecar_raw.decode("utf-8-sig"))
        if not isinstance(metadata, dict) or any(metadata.get(key) != value for key, value in validation.items()):
            raise ValueError("A validação da edição diverge dos capítulos selecionados.")
        digest = hashlib.sha256(raw).hexdigest()
        receipt = {"version": EXPORT_RECEIPT_VERSION, "identity": identity,
                   "relative_path": relative_path, "bytes": len(raw), "sha256": digest,
                   "validation_bytes": len(sidecar_raw), "validation_sha256": hashlib.sha256(sidecar_raw).hexdigest()}
        atomic_write_json(export_dir / "export.receipt.json", receipt)
        atomic_write_json(receipt_path, receipt)
        return {"reference": reference, "relative_path": relative_path,
                "filename": path.name, "bytes": len(raw), "sha256": digest,
                "original": original, "partial": partial, "reused": False}
    except Exception:
        atomic_write_json(export_dir / "EXPORT_FAILED.json", {"reason": "export_validation_failed"})
        raise


def exported_bytes(data_dir: Path | str, item: dict[str, Any]) -> bytes:
    book = resolve_book(data_dir, str(item["reference"]))
    path = (book / str(item["relative_path"])).resolve()
    if not path.is_relative_to(book / "exports") or path.stat().st_size > MAX_AUDIT_BYTES:
        raise ValueError("Edição exportada inválida.")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != item.get("sha256"):
        raise ValueError("A edição mudou desde a exportação.")
    return raw
