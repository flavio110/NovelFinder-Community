"""All reading exports consume persisted Portuguese translations, never source text."""
from pathlib import Path
from io import BytesIO
from html import escape
from zipfile import ZipFile, ZIP_DEFLATED
from novelfinder.services.books_manifest_resume_a1 import load_json_object
from novelfinder.services.books_translation_validation import audit_translations, load_validated_chapter
from novelfinder.services.safe_io import atomic_write_bytes, atomic_write_json


def original_language(directory):
    manifest = load_json_object(Path(directory) / 'manifest.json')
    language = str(manifest.get('source_language') or 'zh-CN')
    return language if language in {'zh-CN', 'en-US', 'pt-BR'} else 'zh-CN'


def original_export_content(directory):
    from novelfinder.services.books_completeness_gate import validate_book_manifest
    from novelfinder.services.books_translation_validation import source_issues, text_digest
    manifest=load_json_object(Path(directory)/'manifest.json')
    gate=validate_book_manifest(manifest)
    if not gate['ready_for_translation'] or any(source_issues(c) for c in manifest.get('chapters',[])):
        raise ValueError('A fonte original precisa passar na validação antes da exportação.')
    chapters=[{'number':c['chapter_number'],'text':c['text'],'sha256':text_digest(c['text'])} for c in manifest['chapters']]
    return f"ORIGINAL CHINÊS — {len(chapters)} capítulos. Esta edição não é uma tradução.",chapters,{'pending_chapters':[]}


def translated_export_content(directory, *, partial=False):
    book = Path(directory)
    manifest = load_json_object(book/'manifest.json')
    audit = audit_translations(book, manifest)
    if audit['manifest_errors']:
        raise ValueError('Manifesto inválido: ' + '; '.join(audit['manifest_errors']))
    if not audit['safe_for_full_dubbing'] and not partial:
        raise ValueError(f"Livro completo indisponível: {audit['completed_chapters']}/{audit['total_chapters']} capítulos validados; {len(audit['pending_chapters'])} pendentes.")
    chapters = []
    for chapter in manifest['chapters']:
        if chapter['chapter_number'] not in audit['translated_chapters']:
            continue
        saved, proof = load_validated_chapter(book, chapter)
        chapters.append({'number':chapter['chapter_number'], 'text':'\n\n'.join(s['translated_text'] for s in saved['segments']), 'sha256':proof['text_sha256']})
    if not chapters:
        raise ValueError('Ainda não há capítulos validados para exportar.')
    header = ('EDIÇÃO PARCIAL — ' if partial else '') + f"{len(chapters)} de {audit['total_chapters']} capítulos validados em português."
    header += '\nRASCUNHO DE TRADUÇÃO AUTOMÁTICA. A validação de idioma e persistência não certifica fidelidade ou qualidade literária; há trechos que precisam de revisão.'
    if audit['pending_chapters']:
        header += '\nCapítulos pendentes, não incluídos: ' + ', '.join(map(str,audit['pending_chapters'])) + '.'
    return header, chapters, audit


def export_translated_book(directory, kind, *, partial=False, original=False, output_directory=None):
    kind = str(kind).lower()
    if kind not in {'txt','docx','pdf'}:
        raise ValueError('Formato não suportado')
    if original:
        partial=False
    header, chapters, audit = original_export_content(directory) if original else translated_export_content(directory, partial=partial)
    language=original_language(directory) if original else 'pt-BR'
    if kind == 'txt':
        body = header + '\n\n' + '\n\n'.join(f"===== Capítulo {c['number']} =====\n\n{c['text']}" for c in chapters)
        data = body.encode('utf-8-sig')
    elif kind == 'docx':
        buffer = BytesIO()
        paras = []
        for paragraph in header.splitlines():
            paras.append('<w:p><w:r><w:t>'+escape(paragraph)+'</w:t></w:r></w:p>')
        for c in chapters:
            paras.append(f'<w:p><w:r><w:rPr><w:b/></w:rPr><w:t>Capítulo {c["number"]}</w:t></w:r></w:p>')
            for paragraph in c['text'].splitlines():
                if paragraph.strip():
                    paras.append('<w:p><w:r><w:t xml:space="preserve">'+escape(paragraph)+'</w:t></w:r></w:p>')
        with ZipFile(buffer,'w',ZIP_DEFLATED) as z:
            z.writestr('[Content_Types].xml','<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/><Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/></Types>')
            z.writestr('_rels/.rels','<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
            z.writestr('word/_rels/document.xml.rels','<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="styles" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>')
            z.writestr('word/styles.xml',f'<?xml version="1.0"?><w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:eastAsia="SimSun"/><w:lang w:val="{language}" w:eastAsia="{language}"/></w:rPr></w:rPrDefault></w:docDefaults></w:styles>')
            z.writestr('word/document.xml','<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'+''.join(paras)+'<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1134" w:right="1134" w:bottom="1134" w:left="1134"/></w:sectPr></w:body></w:document>')
        data=buffer.getvalue()
    else:
        from reportlab.lib.pagesizes import A4
        from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, PageBreak
        from reportlab.lib.styles import getSampleStyleSheet
        buffer=BytesIO();styles=getSampleStyleSheet();story=[]
        if original:
            from reportlab.pdfbase import pdfmetrics
            from reportlab.pdfbase.cidfonts import UnicodeCIDFont
            pdfmetrics.registerFont(UnicodeCIDFont('STSong-Light'))
            styles['Normal'].fontName='STSong-Light'
            styles['Normal'].wordWrap='CJK'
        for paragraph in header.splitlines():
            story.append(Paragraph(escape(paragraph),styles['Normal']))
        for c in chapters:
            story.extend([PageBreak(),Paragraph(f"Capítulo {c['number']}",styles['Heading1'])])
            for paragraph in c['text'].splitlines():
                if paragraph.strip():
                    story.extend([Paragraph(escape(paragraph),styles['Normal']),Spacer(1,6)])
        SimpleDocTemplate(buffer,pagesize=A4,title='Livro em português').build(story)
        data=buffer.getvalue()
    name = f'book.original.{language}.{kind}' if original else f'book.pt-BR.partial.{kind}' if partial else f'book.{kind}'
    destination = Path(output_directory) if output_directory else Path(directory)
    destination.mkdir(parents=True, exist_ok=True)
    path=destination/name
    atomic_write_bytes(path,data)
    atomic_write_json(path.with_suffix(path.suffix+'.validation.json'),{
        'language':language,'original':original,'partial':partial,'chapters':[c['number'] for c in chapters],
        'pending_chapters':audit['pending_chapters'],
        'chapter_text_hashes':{str(c['number']):c['sha256'] for c in chapters}})
    return path
