"""Per-utterance publication and resume for the proposed existing-worker batch mode."""
from pathlib import Path
import hashlib
import json
import math
import os
import re
import tempfile
import wave
import copy

REVISION = 'chatterbox-batch-v3'

_MKDIR_CACHE: set[str] = set()

def restore_default_voice(model, defaults, reference):
    if not reference:
        model.conds = copy.deepcopy(defaults)

def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()

def validate_controls(item):
    rate = str(item['rate'])
    if not re.fullmatch(r'[+-]?\d+(?:\.\d+)?%', rate):
        raise ValueError('Invalid rate')
    factor = 1 + float(rate[:-1]) / 100
    if not .5 <= factor <= 2:
        raise ValueError('Invalid rate range')
    for name, upper in [('exaggeration', 2), ('cfg_weight', 1)]:
        value = float(item[name])
        if not math.isfinite(value) or not 0 <= value <= upper:
            raise ValueError('Invalid ' + name)

def fingerprint(item):
    data = {k: item[k] for k in ('text', 'language', 'rate', 'exaggeration', 'cfg_weight', 'reference')}
    data['reference_sha256'] = digest(item['reference']) if item['reference'] else ''
    data['revision'] = REVISION
    data['model_revision'] = '5bb1f6ee58e50c3b8d408bc82a6d3740c2db6e18'
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()

def validate_wav(path):
    with wave.open(str(path), 'rb') as audio:
        if audio.getnchannels() != 1 or audio.getframerate() != 24000 or audio.getsampwidth() != 2:
            raise ValueError('Invalid WAV format')
        count = audio.getnframes()
        if not 2400 <= count <= 24000 * 120:
            raise ValueError('Invalid WAV duration')
        frames = audio.readframes(count)
        if len(frames) != count * 2 or not any(frames):
            raise ValueError('Truncated or silent WAV')

def receipt_path(output):
    return Path(str(output) + '.clone-receipt.json')

def reusable(item):
    output = Path(item['output'])
    try:
        receipt = json.loads(receipt_path(output).read_text())
        if receipt['fingerprint'] != fingerprint(item) or receipt['sha256'] != digest(output):
            return False
        validate_wav(output)
        return True
    except (OSError, ValueError, KeyError, EOFError, wave.Error):
        return False

def publish(item, render):
    """Caller holds the existing inference lock. Preserve old output on failure."""
    output = Path(item['output'])
    _cb_pd = str(output.parent)
    if _cb_pd not in _MKDIR_CACHE:
        output.parent.mkdir(parents=True, exist_ok=True)
        _MKDIR_CACHE.add(_cb_pd)
    initial = fingerprint(item)
    with tempfile.TemporaryDirectory(prefix='.clone-', dir=output.parent) as directory:
        staged = Path(directory) / 'audio.wav'
        render(staged)
        validate_wav(staged)
        if fingerprint(item) != initial:
            raise ValueError('Reference changed during generation')
        receipt = Path(directory) / 'receipt.json'
        receipt.write_text(json.dumps({'fingerprint': initial, 'sha256': digest(staged)}))
        os.replace(staged, output)
        # If interrupted here, resume rejects the missing/stale receipt.
        os.replace(receipt, receipt_path(output))

def run_items(items, render):
    results = []
    for index, item in enumerate(items):
        try:
            if reusable(item):
                status = 'reused'
            else:
                publish(item, lambda path: render(item, path))
                status = 'completed'
            results.append({'index': index, 'status': status})
        except Exception as error:
            results.append({'index': index, 'status': 'failed', 'error': type(error).__name__ + ': ' + str(error)[:300]})
            # Stop on the first failure; later items remain pending.
            break
    return results
