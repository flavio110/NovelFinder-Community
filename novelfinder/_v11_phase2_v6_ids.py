from __future__ import annotations
import json, os, tempfile, time
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
_LEGACY_ROOT = 'C:\\NovelFinder\\'


def _diagnostic_file(diagnostic_path):
    """Call sites pass an absolute path under the author's C:\\NovelFinder
    install; keep the part after that root and place it under this
    installation's own root, wherever it lives (and on any OS); NOVELFINDER_ROOT,
    when set, wins, as in the other services."""
    text = str(diagnostic_path)
    if text.casefold().startswith(_LEGACY_ROOT.casefold()):
        root = Path(os.environ.get("NOVELFINDER_ROOT") or _PROJECT_ROOT)
        return root.joinpath(*[part for part in text[len(_LEGACY_ROOT):].split('\\') if part])
    return Path(text)

ID_KEYS = ('id','segment_id','segmentId','index','idx','number','segment')
POSITIVE_HINTS = ('blocking','review','needs_review','unsafe','issue','problem','repair')
NEGATIVE_HINTS = ('warning','remaining','all_segments','segments','translated')


def _id_of(item):
    if isinstance(item, bool): return None
    if isinstance(item, int): return item
    if isinstance(item, str) and item.strip().isdigit(): return int(item.strip())
    if isinstance(item, dict):
        for k in ID_KEYS:
            v = item.get(k)
            if isinstance(v, int) and not isinstance(v, bool): return v
            if isinstance(v, str) and v.strip().isdigit(): return int(v.strip())
    for k in ID_KEYS:
        try: v = getattr(item, k)
        except Exception: continue
        if isinstance(v, int) and not isinstance(v, bool): return v
        if isinstance(v, str) and v.strip().isdigit(): return int(v.strip())
    return None


def _ids_from(value, count):
    if isinstance(value, dict): seq = list(value.values())
    elif isinstance(value, (list,tuple,set)): seq = list(value)
    else: return None
    if len(seq) != count: return None
    ids = []
    for item in seq:
        i = _id_of(item)
        if i is None: return None
        ids.append(i)
    if len(set(ids)) != count: return None
    return ids


def _scan_mapping(mapping, prefix, count, out, depth=0):
    if depth > 2 or not isinstance(mapping, dict): return
    for name, value in mapping.items():
        label = f'{prefix}{name}'
        try: ids = _ids_from(value, count)
        except Exception: ids = None
        if ids:
            lname = label.lower()
            score = 0
            for h in POSITIVE_HINTS:
                if h in lname: score += 20
            for h in NEGATIVE_HINTS:
                if h in lname: score -= 20
            if 'blocking' in lname: score += 80
            if 'review' in lname: score += 50
            if 'diagnostic' in lname: score += 10
            out.append({'name': label, 'score': score, 'ids': ids})
        if isinstance(value, dict):
            _scan_mapping(value, label + '.', count, out, depth + 1)


def infer_blocking_ids(blocking_count, local_vars, diagnostic_path):
    try: count = int(blocking_count or 0)
    except Exception: return []
    if count <= 0: return []
    candidates = []
    local_vars = dict(local_vars or {})
    _scan_mapping(local_vars, 'local.', count, candidates)
    diagnostics = local_vars.get('diagnostics')
    if isinstance(diagnostics, dict):
        existing = diagnostics.get('blocking_ids')
        if isinstance(existing, (list,tuple)) and len(existing) == count:
            ids = []
            for x in existing:
                i = _id_of(x)
                if i is None: break
                ids.append(i)
            if len(ids) == count and len(set(ids)) == count:
                return ids
    # dedupe same name/ids, then choose only an unambiguous best ID set
    uniq = {}
    for c in candidates:
        uniq[(c['name'], tuple(c['ids']))] = c
    candidates = list(uniq.values())
    candidates.sort(key=lambda x: (-x['score'], x['name']))
    chosen = []
    status = 'none'
    if candidates:
        best = candidates[0]['score']
        top = [c for c in candidates if c['score'] == best]
        idsets = {tuple(c['ids']) for c in top}
        if len(idsets) == 1:
            chosen = list(next(iter(idsets)))
            status = 'resolved'
        else:
            status = 'ambiguous'
    try:
        p = _diagnostic_file(diagnostic_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        payload = {'timestamp': time.time(), 'blocking_count': count, 'status': status, 'chosen_ids': chosen, 'candidates': candidates}
        fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=p.name + '.', suffix='.tmp')
        os.close(fd)
        Path(tmp).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
        os.replace(tmp, p)
    except Exception:
        pass
    return chosen
