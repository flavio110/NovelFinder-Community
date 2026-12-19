"""Lessons from judge-approved repairs, so the same mistake is not made twice.

After the semantic judge accepts a repaired candidate, ``record_lesson`` stores the
pair (source, rejected text, approved text) with the error category taken from the
judge's own reason. Later runs use it in two ways, both strictly advisory:

* ``lessons_for_prompt``: short "source => approved translation" lines plus one
  short rule per error category, appended to the translator's glossary hints.
* ``known_fix``: the approved text for the *same* source, offered as one more
  alternative candidate. It still has to pass the deterministic gates and the same
  judge; nothing is accepted or relaxed because a lesson exists.

What already existed and is reused: the translation memory (``memory_entries`` /
``translated_memory``) and ``EvolutionaryMemory`` already return an approved text
for an identical source as the draft of the next run (and the draft is judged like
any other). The lessons file adds what they do not keep: the rejected text, the
judge's reason and the error category, which the memories cannot turn into hints.

Storage: one atomic JSON file next to the app's other learning stores
(``data/learning/translation_lessons.json``; the caller derives the path from the
evolutionary-memory path, and passing ``None`` disables storage). Versioned,
de-duplicated per (source, approved text) and capped; an unreadable file is moved
aside instead of being overwritten in place.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

LESSONS_VERSION = 1
MAX_LESSONS = 4000
MAX_TEXT = 400
FILE_NAME = 'translation_lessons.json'
_LOCK = threading.Lock()

# Checked in order; the first group with a hit names the category.
_CATEGORY_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ('numero', ('numero', 'número', 'number', 'quantidade', 'valor', 'unidade', 'magnitude', 'digit')),
    ('negacao', ('negac', 'negação', 'negat', 'nao significa', 'não significa', 'inverte')),
    ('genero', ('genero', 'gênero', 'gender', 'feminino', 'masculino', 'pronome')),
    ('parentesco', ('parent', 'irma', 'irmã', 'irmao', 'irmão', 'tio', 'tia', 'kinship', 'familiar', 'senior', 'sênior')),
    ('titulo', ('titulo', 'título', 'honorific', 'cargo', 'title', 'mestre', 'patriarca')),
    ('calque', ('calco', 'calque', 'literal', 'palavra por palavra', 'tradução literal')),
    ('omissao', ('omit', 'omiss', 'ausen', 'falta', 'faltando', 'deixa de')),
    ('adicao', ('adicion', 'inventa', 'invent', 'addition', 'acrescent', 'nao existe no original', 'não existe no original')),
)
CATEGORY_RULES = {
    'numero': 'Preserve numeros, magnitudes e unidades exatamente como na fonte.',
    'negacao': 'Preserve negacoes e o sentido afirmativo/negativo de cada frase.',
    'genero': 'Mantenha o genero e o pronome do falante ou do referido, conforme o contexto.',
    'parentesco': 'Traduza termos de parentesco e tratamento (irmao/irma, tio, senior) pelo papel exato.',
    'titulo': 'Mantenha titulos e cargos coerentes com o glossario, sem trocar por palavras comuns.',
    'calque': 'Evite traducao palavra por palavra; use a expressao natural do portugues.',
    'omissao': 'Nao omita nenhuma parte da fonte (sujeito, objeto, nomes).',
    'adicao': 'Nao acrescente informacao que a fonte nao tem.',
}


def lessons_path_for(evolutionary_memory_path: Path | str | None) -> Path | None:
    """Lessons file beside the evolutionary memory (data/learning); ``None`` disables storage."""
    if not evolutionary_memory_path:
        return None
    return Path(evolutionary_memory_path).parent / FILE_NAME


def categorize(reason: Any = '', *, omissions: Iterable[Any] = (), additions: Iterable[Any] = (), labels: Iterable[Any] = ()) -> str:
    """Error category from the judge's reason and the quality labels ('outro' when nothing matches)."""
    haystack = ' '.join([str(reason or ''), *(str(x) for x in labels or [])]).casefold()
    for category, words in _CATEGORY_KEYWORDS:
        if any(re.search(r'(?<!\w)' + re.escape(word.casefold()), haystack) for word in words):
            return category
    if any(str(x or '').strip() for x in omissions or []):
        return 'omissao'
    if any(str(x or '').strip() for x in additions or []):
        return 'adicao'
    return 'outro'


def _key(source: str, approved: str) -> str:
    return hashlib.sha256((source + '\0' + approved).encode('utf-8')).hexdigest()[:24]


def _load(path: Path) -> list[dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        _move_aside(path)
        return []
    if not isinstance(data, dict) or data.get('version') != LESSONS_VERSION or not isinstance(data.get('lessons'), list):
        _move_aside(path)
        return []
    return [row for row in data['lessons'] if isinstance(row, dict) and row.get('source') and row.get('accepted')]


def _move_aside(path: Path) -> None:
    try:
        path.replace(path.with_name(f'{path.stem}.unreadable-{int(time.time())}{path.suffix}'))
    except OSError:
        pass


def record_lesson(
    path: Path | str | None, *, source: str, rejected: str, accepted: str, reason: Any = '',
    omissions: Iterable[Any] = (), additions: Iterable[Any] = (), labels: Iterable[Any] = (), provider: str = '',
) -> bool:
    """Store one judge-approved correction. Returns False when disabled, trivial or unwritable."""
    if not path:
        return False
    source = str(source or '').strip()[:MAX_TEXT]
    accepted = str(accepted or '').strip()[:MAX_TEXT]
    rejected = str(rejected or '').strip()[:MAX_TEXT]
    if not source or not accepted or accepted == rejected:
        return False
    target = Path(path)
    row = {
        'key': _key(source, accepted), 'source': source, 'rejected': rejected, 'accepted': accepted,
        'category': categorize(reason, omissions=omissions, additions=additions, labels=labels),
        'reason': str(reason or '')[:300], 'provider': str(provider or '')[:60], 'ts': int(time.time()),
    }
    try:
        from novelfinder.services.safe_io import atomic_write_json
        with _LOCK:
            rows = _load(target)
            previous = next((item for item in rows if item.get('key') == row['key']), None)
            if previous is not None and row['category'] == 'outro':
                row['category'], row['reason'] = previous.get('category', 'outro'), previous.get('reason', '')
            rows = [item for item in rows if item.get('key') != row['key']]
            rows.append(row)
            target.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_json(target, {'version': LESSONS_VERSION, 'lessons': rows[-MAX_LESSONS:]}, attempts=4, delay_seconds=0.05)
        return True
    except Exception:
        return False


def load_lessons(path: Path | str | None) -> list[dict[str, Any]]:
    return _load(Path(path)) if path else []


def known_fixes(path: Path | str | None) -> dict[str, str]:
    """source -> latest approved text, read once (use this when checking many rows)."""
    return {str(row['source']): str(row['accepted']) for row in load_lessons(path)}


def known_fix(path: Path | str | None, source: str) -> str:
    """Latest approved text recorded for exactly this source ('' when none)."""
    wanted = str(source or '').strip()[:MAX_TEXT]
    return known_fixes(path).get(wanted, '') if wanted else ''


def lessons_for_prompt(path: Path | str | None, sources: Iterable[str], limit: int = 8) -> list[str]:
    """Advisory hints: approved pairs for sources of this run, then one rule per category seen."""
    wanted = {str(s or '').strip()[:MAX_TEXT] for s in sources} - {''}
    if not wanted or limit <= 0:
        return []
    latest: dict[str, dict[str, Any]] = {}
    for row in load_lessons(path):
        if row.get('source') in wanted:
            latest[row['source']] = row
    rows = list(latest.values())[-limit:]
    categories = []
    for row in rows:
        category = row.get('category')
        if category in CATEGORY_RULES and category not in categories:
            categories.append(category)
    hints = [f'Licao aprovada: {row["source"]} => {row["accepted"]}' for row in rows]
    hints.extend(f'Regra ({category}): {CATEGORY_RULES[category]}' for category in categories)
    return hints[:limit + len(CATEGORY_RULES)]
