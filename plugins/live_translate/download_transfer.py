"""Fetch pinned artifacts to private temporary files before publishing verified bytes."""
import hashlib
from http.client import IncompleteRead
import os
from pathlib import Path
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

if __package__:
    from .download_proxy import open_download
else:
    from download_proxy import open_download


MIRRORS = {
    'https://files.pythonhosted.org/packages/': 'https://pypi.tuna.tsinghua.edu.cn/packages/',
    'https://huggingface.co/': 'https://hf-mirror.com/',
}
GITHUB_ASSETS = {
    'https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx':
        'https://api.github.com/repos/k2-fsa/sherpa-onnx/releases/assets/271935959',
    'https://github.com/k2-fsa/sherpa-onnx/releases/download/audio-tagging-models/'
    'sherpa-onnx-zipformer-small-audio-tagging-2024-04-15.tar.bz2':
        'https://api.github.com/repos/k2-fsa/sherpa-onnx/releases/assets/162164735',
    'https://github.com/ggml-org/llama.cpp/releases/download/b12211/llama-b12211-bin-win-cpu-x64.zip':
        'https://api.github.com/repos/ggml-org/llama.cpp/releases/assets/724569181',
}


class InvalidDownload(ValueError):
    pass


def _sources(url, digest, preferred):
    candidates = [url]
    if digest:
        if url in GITHUB_ASSETS:
            candidates.append(GITHUB_ASSETS[url])
        for official, mirror in MIRRORS.items():
            if url.startswith(official):
                candidates.append(mirror + url[len(official):])
                break
    family = urllib.parse.urlsplit(url).hostname
    candidates.sort(key=lambda source: urllib.parse.urlsplit(source).hostname != preferred.get(family))
    return family, candidates


def _check_cancel(cancel):
    if cancel is not None and cancel.is_set():
        raise InterruptedError('Model setup cancelled')


def _receive(url, file, total, range_size, progress, cancel):
    """Keep only a contiguous prefix. A 200 reply to Range restarts from byte zero."""
    offset = file.seek(0, os.SEEK_END) if total else 0
    last = 0.
    while total is None or offset < total:
        _check_cancel(cancel)
        headers = {'User-Agent': 'DDM-LiveTranslate-Setup', 'Accept-Encoding': 'identity'}
        if url.startswith('https://api.github.com/'):
            headers['Accept'] = 'application/octet-stream'
        request_url = url
        if total is not None:
            end = min((offset // range_size + 1) * range_size, total) - 1
            headers['Range'] = f'bytes={offset}-{end}'
            request_url += ('&' if '?' in url else '?') + f'download=true&ddm_range={offset}'
        request = urllib.request.Request(request_url, headers=headers)
        with open_download(request, timeout=15) as response:
            content_range = response.headers.get('Content-Range')
            status = getattr(response, 'status', None)
            if content_range is not None or status == 206:
                if total is None or content_range != f'bytes {offset}-{end}/{total}':
                    raise InvalidDownload('Unexpected model download range')
                expected = end + 1
            else:
                length = response.headers.get('Content-Length')
                try:
                    expected = int(length) if length is not None else total
                except ValueError as error:
                    raise InvalidDownload('Unexpected model download size') from error
                if total is not None and expected != total:
                    raise InvalidDownload('Unexpected model download size')
                file.seek(0)
                file.truncate()
                offset = 0
            read = getattr(response, 'read1', response.read)
            while True:
                _check_cancel(cancel)
                chunk = read(256 * 1024)
                if not chunk:
                    break
                if expected is not None and offset + len(chunk) > expected:
                    raise InvalidDownload('Unexpected model download size')
                file.write(chunk)
                offset += len(chunk)
                now = time.monotonic()
                if progress and (now - last >= .25 or offset == (total or expected)):
                    progress(offset, total or expected or 0)
                    last = now
            if expected is not None and offset != expected:
                raise IncompleteRead(b'', expected - offset)
            if total is None:
                return


def matches_digest(file, digest, cancel=None):
    file.seek(0)
    actual = hashlib.sha256()
    for chunk in iter(lambda: file.read(4 * 1024 * 1024), b''):
        _check_cancel(cancel)
        actual.update(chunk)
    return actual.hexdigest() == digest


TRANSFER_ERRORS = (urllib.error.URLError, TimeoutError, ConnectionError, ssl.SSLError, IncompleteRead, InvalidDownload)


def _from_source(source, file, digest, total, range_size, progress, cancel):
    for attempt in range(2):
        start = file.seek(0, os.SEEK_END)
        try:
            _receive(source, file, total, range_size, progress, cancel)
            if digest and not matches_digest(file, digest, cancel):
                raise InvalidDownload('Downloaded file checksum does not match the pinned artifact')
            _check_cancel(cancel)
            return
        except TRANSFER_ERRORS as error:
            if isinstance(error, InvalidDownload):
                file.seek(0)
                file.truncate()
                # Start fresh if an earlier attempt left a corrupt prefix.
                repeat = bool(start)
            else:
                repeat = file.tell() > start
            if attempt or not repeat:
                raise


def fetch_verified(url, destination, digest, *, total, range_size, progress, cancel, preferred):
    _check_cancel(cancel)
    destination.parent.mkdir(parents=True, exist_ok=True)
    family, sources = _sources(url, digest, preferred)
    # Claim the saved prefix by rename. Concurrent preparations use different working files.
    saved = destination.with_name(destination.name + '.' + digest[:12] + '.resume') if total else None
    partial = destination.with_name(f'{destination.name}.{uuid.uuid4().hex}.part')
    partial.touch(exist_ok=False)
    try:
        if saved is not None:
            try:
                saved.replace(partial)
            except FileNotFoundError:
                pass
        with partial.open('r+b') as file:
            for index, source in enumerate(sources):
                try:
                    _from_source(source, file, digest, total, range_size, progress, cancel)
                    break
                except TRANSFER_ERRORS as error:
                    error.download_host = urllib.parse.urlsplit(source).hostname
                    if index == len(sources) - 1:
                        raise
        partial.replace(destination)
        preferred[family] = urllib.parse.urlsplit(source).hostname
    except BaseException:
        if saved is not None and partial.exists() and 0 < partial.stat().st_size < total:
            partial.replace(saved)
        raise
    finally:
        partial.unlink(missing_ok=True)
