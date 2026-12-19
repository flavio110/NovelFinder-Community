"""Conservative paragraph extraction and explicit multipart chapter validation."""
import re
from urllib.parse import urljoin, urlsplit
from hashlib import sha256
from bs4 import BeautifulSoup

from novelfinder.services.books_chapter_fetch_a1 import _http_origin, fetch_chapter


def reading_page(html):
    soup = BeautifulSoup(html, 'html.parser')
    heading = soup.find('h1')
    if heading is None:
        raise ValueError('Título do capítulo não identificado')
    title = heading.get_text(' ', strip=True)
    part = re.search(r'[（(]\s*(\d+)\s*/\s*(\d+)\s*[）)]', title)
    identity = re.sub(r'\s+', ' ', title[:part.start()] if part else title).strip()
    links = [(a.get_text(' ', strip=True), a['href'], a.get('rel', [])) for a in soup.find_all('a', href=True)]
    for node in soup.select('script,style,nav,header,footer,aside,form,button,iframe'):
        node.decompose()
    candidates = []
    for node in soup.find_all(['article', 'main', 'section', 'div']):
        paragraphs = [p.get_text(' ', strip=True) for p in node.find_all('p', recursive=False) if not p.find('a')]
        text = '\n\n'.join(p for p in paragraphs if p)
        if len(text) > 100:
            candidates.append(text)
    if not candidates:
        raise ValueError('Bloco de leitura não identificado com confiança')
    text = max(candidates, key=len)
    return dict(title=identity, part=int(part[1]) if part else 1,
                total=int(part[2]) if part else 1, text=text, links=links)


def _normalized_identity(url):
    """Identity of a part URL ignoring fragment and origin spelling."""
    parts = urlsplit(url)
    origin = _http_origin(url)
    return (origin, parts.path or '/', parts.query)


def _next_part_url(page, current_url, sources):
    """Resolve the single declared next part, refusing anything unsafe.

    A declared next link that is cross-origin, credentialed, malformed or
    ambiguous is a hard failure before any transport: silently filtering it
    out could assemble a chapter from the wrong work.
    """
    origin = _http_origin(current_url)
    choices = []
    for label, href, rel in page['links']:
        if 'next' not in rel and not re.search(
                r'next|pr[oó]xim|seguinte|下一|下页|下頁', label, re.I):
            continue
        if (not href or href != href.strip() or '\\' in href
                or any(ord(char) <= 32 or ord(char) == 127 for char in href)):
            raise ValueError('Próxima parte com URL insegura')
        absolute = urljoin(current_url, href)
        absolute = urlsplit(absolute)._replace(fragment='').geturl()
        try:
            if _http_origin(absolute) != origin:
                raise ValueError('Próxima parte fora da origem')
            identity = _normalized_identity(absolute)
        except ValueError:
            raise ValueError('Próxima parte com URL insegura') from None
        if identity not in [item[0] for item in choices]:
            choices.append((identity, absolute))
    seen = {_normalized_identity(source) for source in sources}
    choices = [item for item in choices if item[0] not in seen]
    # A next link that only points back at an already collected page is not
    # a usable continuation, exactly like a missing or ambiguous one.
    if len(choices) != 1:
        raise ValueError('Próxima parte ausente ou ambígua')
    return choices[0][1]


def collect_reading_pages(url, html, fetcher, max_pages=12):
    """Collect a declared multipart chapter through the bounded fetch.

    At most twelve parts (or ``max_pages`` when smaller), at most two fetch
    attempts per additional part, same origin throughout, identity and
    order validated by the real parser.  The ordered fetch telemetry is
    returned on success and attached to any raised exception, prepended by
    callers with the initial fetch trace.
    """
    telemetry = []
    try:
        limit = int(max_pages)
    except (TypeError, ValueError):
        limit = 0
    limit = min(limit, 12)
    try:
        _http_origin(url)
        page = reading_page(html)
        if page['part'] != 1 or not 1 <= page['total'] <= limit:
            raise ValueError('Sequência de partes incompleta ou acima do limite')
        title, total = page['title'], page['total']
        texts, sources, seen = [], [], set()
        current_url = url
        for expected in range(1, total + 1):
            if page['title'] != title or page['part'] != expected or page['total'] != total:
                raise ValueError('Parte pertence a outro capítulo ou está fora de ordem')
            digest = sha256(page['text'].encode()).hexdigest()
            if digest in seen:
                raise ValueError('Parte duplicada')
            seen.add(digest)
            texts.append(page['text'])
            sources.append(current_url)
            if expected == total:
                break
            next_url = _next_part_url(page, current_url, sources)
            try:
                final_url, body, _status, attempts = fetch_chapter(
                    url=next_url, fetcher=fetcher, max_attempts=2)
            except BaseException as exc:
                prior = getattr(exc, 'books_fetch_telemetry', None) or []
                exc.books_fetch_telemetry = telemetry + list(prior)
                raise
            telemetry.extend(attempts)
            current_url = final_url
            page = reading_page(body)
    except BaseException as exc:
        if not hasattr(exc, 'books_fetch_telemetry'):
            exc.books_fetch_telemetry = telemetry
        raise
    return {'text': '\n\n'.join(texts), 'source_pages': sources,
            'parts_validated': True, 'extraction_version': 'reading-content-1',
            'fetch_telemetry': telemetry}
