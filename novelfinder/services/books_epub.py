"""Atomic EPUB export from the same validated chapters used by the narrator."""
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
from html import escape
import re

_XML_INVALID = re.compile(r"[^\x09\x0a\x0d\x20-\ud7ff\ue000-\ufffd]")


def _xml_text(value) -> str:
    return escape(_XML_INVALID.sub("", str(value or "")))


def _xml_attr(value) -> str:
    return escape(_XML_INVALID.sub("", str(value or "")), quote=True)
from novelfinder.services.books_manifest_resume_a1 import load_json_object
from novelfinder.services.books_translation_validation import audit_translations, load_validated_chapter
from novelfinder.services.safe_io import atomic_write_bytes, atomic_write_json


def export_translated_epub(directory, *, partial=False, original=False, output_directory=None):
    book = Path(directory)
    from novelfinder.services.books_exports import original_export_content, original_language, translated_export_content
    header, chapters, audit = original_export_content(book) if original else translated_export_content(book, partial=partial)
    language = original_language(book) if original else 'pt-BR'
    if original:
        partial = False
    buffer = BytesIO()
    items, spine, navigation, hashes = [], [], [], {}
    with ZipFile(buffer, 'w', ZIP_DEFLATED) as epub:
        epub.writestr('mimetype', 'application/epub+zip', compress_type=0)
        epub.writestr('META-INF/container.xml', '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
        for chapter in chapters:
            number = chapter['number']
            href, ident = f'chapter-{number}.xhtml', f'chapter{number}'
            body = ''.join('<p>'+_xml_text(p)+'</p>' for p in chapter['text'].splitlines() if p.strip())
            epub.writestr('OEBPS/'+href, f'<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml" xml:lang="{_xml_attr(language)}"><head><title>Capítulo {number}</title></head><body><h1>Capítulo {number}</h1>{body}</body></html>')
            items.append(f'<item id="{ident}" href="{href}" media-type="application/xhtml+xml"/>')
            spine.append(f'<itemref idref="{ident}"/>')
            navigation.append(f'<li><a href="{href}">Capítulo {number}</a></li>')
            hashes[str(number)] = chapter['sha256']
        epub.writestr('OEBPS/nav.xhtml', '<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"><head><title>Sumário</title></head><body><nav epub:type="toc"><ol>'+''.join(navigation)+'</ol></nav></body></html>')
        title = _xml_text(header)
        epub.writestr('OEBPS/content.opf', f'<?xml version="1.0" encoding="utf-8"?><package xmlns="http://www.idpf.org/2007/opf" unique-identifier="bookid" version="3.0"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="bookid">novelfinder-{_xml_text(book.name)}</dc:identifier><dc:title>{title}</dc:title><dc:language>{_xml_text(language)}</dc:language><meta property="dcterms:modified">1970-01-01T00:00:00Z</meta></metadata><manifest>'+''.join(items)+'<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/></manifest><spine>'+''.join(spine)+'</spine></package>')
    content = buffer.getvalue()
    with ZipFile(BytesIO(content)) as check:
        if check.testzip() is not None:
            raise IOError('EPUB_ZIP_INVALID')
    destination = Path(output_directory) if output_directory else book
    destination.mkdir(parents=True, exist_ok=True)
    path = destination/(f'book.original.{language}.epub' if original else 'book.pt-BR.partial.epub' if partial else 'book.epub')
    atomic_write_bytes(path, content)
    atomic_write_json(path.with_suffix('.epub.validation.json'), {'validated': True, 'original':original,'partial':partial,'language':language,'chapter_text_hashes': hashes,'pending_chapters':audit['pending_chapters']})
    return path
