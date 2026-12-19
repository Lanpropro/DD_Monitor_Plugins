"""OpenAI-compatible subtitle requests. Only send the chosen mix or cue text."""
import http.client
import json
import math
import struct
from urllib.parse import urlsplit
from uuid import uuid4

from .media import check_cancel


def endpoint(service):
    try:
        url = urlsplit(service['url'])
        if url.port == 0:
            raise ValueError()
    except ValueError:
        raise ValueError('请检查 API 地址和端口。') from None
    local = url.hostname in ('127.0.0.1', 'localhost', '::1')
    if (not url.hostname or url.username is not None or url.query or url.fragment or
            not (url.scheme == 'https' or local and url.scheme == 'http')):
        raise ValueError('请填写 HTTPS 接口根地址，不包含凭据或查询参数。本机可使用 HTTP。')
    if not service['model'].strip() or any(c in service['model'] for c in '\r\n'):
        raise ValueError('请填写模型名称。')
    if not service['key'] and not local:
        raise ValueError('请填写 API 密钥。')
    if service['key'] and (not service['key'].isascii() or not service['key'].isprintable()):
        raise ValueError('请检查 API 密钥格式。')
    return url


def post(service, route, content, body):
    url = endpoint(service)
    client = http.client.HTTPSConnection if url.scheme == 'https' else http.client.HTTPConnection
    connection = client(url.hostname, url.port, timeout=90)
    headers = {'Content-Type': content}
    if service['key']:
        headers['Authorization'] = 'Bearer ' + service['key']
    try:
        connection.request('POST', url.path.rstrip('/') + route, body, headers)
        response = connection.getresponse()
        if response.status != 200:
            raise RuntimeError(f'字幕 API 请求失败（HTTP {response.status}），请检查地址、密钥和模型。')
        return json.loads(response.read(4 * 1024 * 1024))
    except (ValueError, http.client.HTTPException, OSError):
        raise RuntimeError('字幕 API 连接失败或返回格式错误，请检查地址和服务状态。') from None
    finally:
        connection.close()


def recognize(job, audio, service, language, publish):
    # 10 minutes of the editor's mono 16 kHz s16le mix is under 20 MB.
    size = audio.stat().st_size
    if not size or size % 2:
        raise ValueError('识别音频的格式不正确。')
    fields = {'model': service['model'], 'response_format': 'verbose_json',
              'timestamp_granularities[]': 'segment'}
    if language:
        fields['language'] = {'Chinese':'zh', 'English':'en', 'Japanese':'ja', 'Korean':'ko'}[language]
    rows = []
    with audio.open('rb') as stream:
        while pcm := stream.read(600 * 32000):
            check_cancel(job)
            n = len(pcm)
            offset = (stream.tell() - n) / 32000
            boundary = uuid4().hex
            form = ''.join(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'
                           for k, v in fields.items())
            form += (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="audio.wav"\r\n'
                     'Content-Type: audio/wav\r\n\r\n')
            header = struct.pack('<4sI4s4sIHHIIHH4sI', b'RIFF', 36+n, b'WAVE', b'fmt ', 16, 1,
                                 1, 16000, 32000, 2, 16, b'data', n)
            result = post(service, '/audio/transcriptions', 'multipart/form-data; boundary='+boundary,
                          form.encode() + header + pcm + f'\r\n--{boundary}--\r\n'.encode())
            check_cancel(job)
            if not isinstance(result, dict) or not isinstance(result.get('segments'), list):
                raise RuntimeError('识别 API 未返回分段时间，请选择支持 verbose_json 和 segments 的模型。')
            for segment in result['segments']:
                try:
                    start, end = float(segment['start']), float(segment['end'])
                    text = segment['text']
                except (KeyError, ValueError, TypeError):
                    raise RuntimeError('识别 API 返回的字幕分段无效。') from None
                if not (math.isfinite(start) and math.isfinite(end) and isinstance(text, str)):
                    raise RuntimeError('识别 API 返回的字幕分段无效。')
                end = min(n / 32000, end)
                if 0 <= start < end and text.strip():
                    row = dict(start=offset+start, end=offset+end, text=text.strip())
                    rows.append(row)
                    if publish:
                        publish(row)
            job.progress = .25 + .35 * stream.tell() / size
    return rows


def translate(service, messages):
    payload = dict(model=service['model'], messages=messages, stream=False)
    result = post(service, '/chat/completions', 'application/json', json.dumps(payload).encode())
    try:
        choice = result['choices'][0]
        text = choice['message']['content']
        if choice.get('finish_reason') != 'length' and isinstance(text, str) and text.strip():
            return ' '.join(text.split())
    except (KeyError, TypeError, IndexError):
        pass
    raise RuntimeError('翻译 API 未返回完整译文。')
