"""Bounded CPU operations for the existing NovelFinder native execution bridge.

Installed outside the writable share. No caller-supplied code or shell commands.
"""
from __future__ import annotations
import hashlib
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import socket
import ssl
import subprocess
import sys
import time
import urllib.request
import urllib.parse
from contextlib import contextmanager

OPS = frozenset({'hash', 'storage', 'preprocess', 'python', 'ffmpeg', 'download', 'ollama', 'tts_health', 'tts_local', 'audio_batch', 'dubbing_fit_v1', 'rapidocr_cpu_v1', 'rapidocr_cpu_batch_v1'})
MAX_BYTES = 64 * 1024 * 1024

def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()

def atomic(path, obj):
    path = Path(path)
    tmp = path.with_suffix('.tmp')
    with tmp.open('w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)

@contextmanager
def exclusive(path):
    import msvcrt
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as f:
        if f.tell() == 0:
            f.write(b'0')
            f.flush()
        f.seek(0)
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise RuntimeError('MAX_PARALLEL_JOBS_BUSY')
        try:
            yield
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)

def validate(spec):
    if not isinstance(spec, dict) or spec.get('op') not in OPS:
        raise ValueError('UNSUPPORTED_OPERATION')
    if spec.get('op') in {'rapidocr_cpu_v1', 'rapidocr_cpu_batch_v1'}:
        # OCR specs carry their own exact contract; delegate instead of
        # widening the generic option allowlist below. Without this the
        # batch bridge's pre-dispatch validation always refused, so the
        # uncertainty fence could never engage.
        try:
            from . import ocr_batch_candidate as _batch
            from . import worker_ocr_v1 as _ocr
        except ImportError:  # standalone executor copy on the worker
            import ocr_batch_candidate as _batch
            import worker_ocr_v1 as _ocr
        if spec['op'] == 'rapidocr_cpu_v1':
            return _ocr.validate_spec(spec)
        return _batch.validate_batch(spec, validate_frame=_ocr.validate_spec)
    if spec.get('op') == 'tts_health':
        if set(spec) != {'op', 'probe_id'} or not re.fullmatch(r'[a-f0-9]{16,32}', str(spec.get('probe_id') or '')):
            raise ValueError('TTS_HEALTH_OPTIONS')
        return spec
    if spec.get('op') == 'tts_local':
        if set(spec) != {'op', 'text', 'rate'}:
            raise ValueError('TTS_OPTIONS')
        text = spec.get('text')
        rate = spec.get('rate')
        if not isinstance(text, str) or not text.strip() or len(text) > 1000:
            raise ValueError('TTS_TEXT_LIMIT')
        if not isinstance(rate, str) or not re.fullmatch(r'[+-]?\d{1,2}%', rate) or abs(int(rate.rstrip('%'))) > 50:
            raise ValueError('TTS_RATE_LIMIT')
        if any((ord(char) < 32 and char not in '\\n\\r\\t') or 0xD800 <= ord(char) <= 0xDFFF for char in text):
            raise ValueError('TTS_TEXT_CONTROL')
        return spec
    if spec.get('op') == 'dubbing_fit_v1':
        if set(spec) != {'op', 'input', 'input_sha256', 'target_seconds', 'fit_mode', 'voice_quality_mode', 'scene_type'}:
            raise ValueError('FIT_UNSUPPORTED_OPTIONS')
        from .distributed_dubbing_fit_a152 import build_fit_spec
        return build_fit_spec(
            input_path=spec.get('input', ''), input_sha256=spec.get('input_sha256', ''),
            target_seconds=spec.get('target_seconds', 0), fit_mode=spec.get('fit_mode', ''),
            voice_quality_mode=spec.get('voice_quality_mode', ''), scene_type=spec.get('scene_type', ''),
        )
    if set(spec) - {'op', 'input', 'input_sha256', 'url', 'prompt'}:
        raise ValueError('UNSUPPORTED_OPTIONS')
    op = spec['op']
    if op in {'hash', 'storage', 'preprocess', 'python', 'ffmpeg', 'audio_batch'}:
        p = str(spec.get('input', ''))
        if not p or '\\' in p or ':' in p or p.startswith('/') or '..' in p.split('/'):
            raise ValueError('RELATIVE_INPUT_REQUIRED')
        if not re.fullmatch('[0-9a-f]{64}', str(spec.get('input_sha256', ''))):
            raise ValueError('INPUT_HASH_REQUIRED')
    if op == 'ollama' and not (0 < len(str(spec.get('prompt', ''))) <= 2000):
        raise ValueError('PROMPT_LIMIT')
    if op == 'download':
        url = str(spec.get('url', ''))
        parsed = urllib.parse.urlsplit(url)
        if len(url) > 2000 or parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password or parsed.port not in (None, 443) or any(ord(c) < 32 for c in url):
            raise ValueError('PUBLIC_HTTPS_ONLY')
        if parsed.hostname.casefold() in {'localhost', 'nf-worker01'}:
            raise ValueError('PRIVATE_HOST_REJECTED')
        try:
            address = ipaddress.ip_address(parsed.hostname)
        except ValueError:
            address = None
        if address is not None and not address.is_global:
            raise ValueError('PRIVATE_ADDRESS_REJECTED')
    return spec

def identity(spec):
    validate(spec)
    if isinstance(spec, dict) and spec.get('op') == 'rapidocr_cpu_batch_v1':
        # Native batch identity: digest of the batch without batch_id,
        # which validate_batch has just re-verified.
        return spec['batch_id']
    if isinstance(spec, dict) and spec.get('op') == 'rapidocr_cpu_v1':
        try:
            from . import worker_ocr_v1 as _ocr
        except ImportError:
            import worker_ocr_v1 as _ocr
        return _ocr.identity(spec)
    return hashlib.sha256(json.dumps(spec, sort_keys=True, separators=(',', ':')).encode()).hexdigest()

def public_download(url, out):
    deadline = time.monotonic() + 30
    for redirect in range(4):
        validate({'op': 'download', 'url': url})
        parsed = urllib.parse.urlsplit(url)
        host = parsed.hostname.encode('idna').decode('ascii')
        addresses = list(dict.fromkeys(row[4][0] for row in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)))
        if not addresses or any(not ipaddress.ip_address(a).is_global for a in addresses):
            raise ValueError('PRIVATE_DNS_REJECTED')
        # Connect to the vetted IP, but verify TLS for the original hostname.
        # This avoids a second DNS lookup and rebinding into the LAN.
        conn = http.client.HTTPSConnection(host, timeout=10)
        raw = socket.create_connection((addresses[0], 443), timeout=10)
        try:
            conn.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=host)
            target = urllib.parse.urlunsplit(('', '', parsed.path or '/', parsed.query, ''))
            conn.request('GET', target, headers={'User-Agent': 'NovelFinderWorker/1', 'Accept-Encoding': 'identity'})
            response = conn.getresponse()
            if response.status in (301, 302, 303, 307, 308):
                url = urllib.parse.urljoin(url, response.getheader('Location', ''))
                continue
            if response.status != 200:
                raise ValueError('DOWNLOAD_HTTP_' + str(response.status))
            size = 0
            with Path(out).open('wb') as f:
                while True:
                    chunk = response.read(65536)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > MAX_BYTES or time.monotonic() > deadline:
                        raise ValueError('DOWNLOAD_LIMIT')
                    f.write(chunk)
            return
        finally:
            conn.close()
            raw.close()
    raise ValueError('REDIRECT_LIMIT')

def execute(spec, root, ffmpeg=''):
    validate(spec)
    if spec['op'] in {'tts_health', 'tts_local'}:
        raise RuntimeError('TTS_REQUIRES_NATIVE_WORKER')
    if spec['op'] in {'rapidocr_cpu_v1', 'rapidocr_cpu_batch_v1'}:
        # Fail closed: this generic executor has no OCR engine. Returning
        # a bare ok here would fake a completed remote OCR.
        raise RuntimeError('OCR_REQUIRES_NATIVE_WORKER')
    root = Path(root).resolve()
    op = spec['op']
    job = root / 'compute_jobs' / identity(spec)
    job.mkdir(parents=True, exist_ok=True)
    source = None
    if op in {'hash', 'storage', 'preprocess', 'python', 'ffmpeg'}:
        source = (root / spec['input']).resolve()
        if not source.is_relative_to(root) or not source.is_file() or source.stat().st_size > MAX_BYTES:
            raise ValueError('INPUT_PATH_OR_SIZE')
        if digest(source) != spec['input_sha256']:
            raise ValueError('INPUT_HASH_MISMATCH')
    result = {'ok': True, 'node': socket.gethostname(), 'op': op, 'job_id': identity(spec), 'paid': False, 'gpu': False}
    out = None
    if op == 'hash':
        result.update(sha256=digest(source), bytes=source.stat().st_size)
    elif op == 'storage':
        out = job / 'copy.bin'
        shutil.copyfile(source, out)
    elif op == 'preprocess':
        text = source.read_text(encoding='utf-8-sig')
        out = job / 'normalized.txt'
        out.write_text('\n'.join(line.rstrip() for line in text.replace('\r\n', '\n').splitlines()) + '\n', encoding='utf-8')
    elif op == 'python':
        # Fixed Python computation: UTF-8 text statistics, never eval/exec.
        text = source.read_text(encoding='utf-8-sig')
        result.update(characters=len(text), words=len(text.split()), lines=len(text.splitlines()))
    elif op == 'ffmpeg':
        if not ffmpeg or not Path(ffmpeg).is_file():
            raise RuntimeError('FFMPEG_UNAVAILABLE')
        out = job / 'audio.wav'
        formats = {'.wav': 'wav', '.mp3': 'mp3', '.flac': 'flac'}
        if source.suffix.casefold() not in formats:
            raise ValueError('FFMPEG_AUDIO_FORMAT_NOT_ALLOWED')
        p = subprocess.run([ffmpeg, '-nostdin', '-v', 'error', '-y', '-threads', '1', '-protocol_whitelist', 'file,pipe', '-f', formats[source.suffix.casefold()], '-i', str(source), '-t', '30', '-vn', '-ac', '1', '-ar', '16000', '-threads', '1', str(out)], capture_output=True, timeout=60)
        try:
            _dwe_sz = out.stat().st_size if not p.returncode else 0
        except OSError:
            _dwe_sz = 0
        if _dwe_sz < 44:
            raise RuntimeError('FFMPEG_FAILED')
    elif op == 'download':
        out = job / 'download.txt'
        public_download(spec['url'], out)
    elif op == 'ollama':
        body = {'model': 'qwen2.5:0.5b-instruct', 'prompt': spec['prompt'], 'stream': False, 'keep_alive': '10m', 'options': {'num_gpu': 0, 'num_thread': 2, 'num_ctx': 1024, 'num_predict': 96, 'temperature': 0}}
        req = urllib.request.Request('http://127.0.0.1:11434/api/generate', data=json.dumps(body).encode(), headers={'Content-Type': 'application/json'})
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=90) as response:
            data = json.loads(response.read(1024 * 1024))
        if not data.get('done') or not data.get('response'):
            raise RuntimeError('OLLAMA_INCOMPLETE')
        out = job / 'response.txt'
        out.write_text(data['response'], encoding='utf-8')
        result['eval_count'] = data.get('eval_count')
    if out:
        result.update(output=str(out.relative_to(root)).replace('\\', '/'), sha256=digest(out), bytes=out.stat().st_size)
    return result

def run_bounded(spec, root, ffmpeg=''):
    job_id = identity(spec)
    root = Path(root).resolve()
    with exclusive(root / 'compute_jobs' / 'execution.lock'):
        job = root / 'compute_jobs' / job_id
        job.mkdir(parents=True, exist_ok=True)
        receipt = job / 'receipt.json'
        if receipt.exists():
            result = json.loads(receipt.read_text(encoding='utf-8'))
            if result.get('job_id') == job_id and result.get('ok'):
                out = result.get('output')
                if not out or ((root / out).is_file() and digest(root / out) == result.get('sha256')):
                    return {**result, 'reused': True}
        import psutil
        proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '--child', str(root), ffmpeg], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        try:
            stdout, stderr = proc.communicate(json.dumps(spec), timeout=120)
        except subprocess.TimeoutExpired:
            children = psutil.Process(proc.pid).children(recursive=True)
            for child in children:
                try:
                    child.kill()
                except psutil.NoSuchProcess:
                    pass
            proc.kill()
            proc.wait(timeout=10)
            _, alive = psutil.wait_procs(children, timeout=10)
            if alive:
                raise RuntimeError('CHILD_TERMINATION_UNCONFIRMED')
            raise RuntimeError('EXECUTION_TIMEOUT')
        if proc.returncode:
            raise RuntimeError('OPERATION_FAILED:' + stderr[-300:])
        result = json.loads(stdout)
        if result.get('job_id') != job_id or not result.get('ok'):
            raise RuntimeError('RESULT_IDENTITY_MISMATCH')
        atomic(receipt, result)
        return result

def main():
    spec = json.loads(sys.stdin.read(16000))
    if len(sys.argv) > 1 and sys.argv[1] == '--child':
        result = execute(spec, sys.argv[2], sys.argv[3])
    else:
        root = Path(os.environ.get('NOVELFINDER_WORKER_SHARED_ROOT') or r'E:\NovelFinderWorker\shared')
        config = json.loads(Path(__file__).with_suffix('.json').read_text(encoding='utf-8-sig'))
        import psutil
        if socket.gethostname().casefold() != 'nf-worker01' or psutil.virtual_memory().available < 2 * 1024**3 or shutil.disk_usage(root).free < 5 * 1024**3 or psutil.cpu_percent(interval=1) > 85:
            raise RuntimeError('WORKER_RESOURCE_GATE')
        result = run_bounded(spec, root, config['ffmpeg'])
    print(json.dumps(result, ensure_ascii=False))

if __name__ == '__main__':
    main()
