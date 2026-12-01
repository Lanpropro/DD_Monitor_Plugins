"""Read one compatible chat completion, preserving stream event boundaries."""
import json
import re


class InvalidCompletion(ValueError):
    """A locally defined message safe to show in the caption status."""


def display_text(raw, *, partial=False):
    text = re.sub(r'<think>.*?</think>', '', raw, flags=re.I | re.S)
    start = text.lower().find('<think>')
    if start >= 0:
        if not partial:
            raise InvalidCompletion('翻译未返回有效正文，已保留原文')
        text = text[:start]
    if partial:
        # A delimiter may itself arrive in several deltas.
        start = text.rfind('<')
        if start >= 0 and '<think>'.startswith(text[start:].lower()):
            text = text[:start]
    if len(text) > 2000:
        raise InvalidCompletion('翻译未返回有效正文，已保留原文')
    return text.strip()


def read_completion(response, on_content, active):
    limit = 65536
    if on_content is None:
        raw = response.read(limit + 1)
    else:
        line = response.readline(limit + 1)
        kind = getattr(response, 'headers', {}).get('Content-Type', '').lower()
        if 'text/event-stream' in kind or line.startswith((b'data:', b':', b'event:', b'id:')):
            return _read_events(response, line, active, on_content)
        raw = line + response.read(max(0, limit + 1 - len(line)))
    if len(raw) > limit:
        raise InvalidCompletion('翻译响应过大，已保留原文')
    return json.loads(raw)['choices'][0]['message']['content']


def _read_events(response, line, active, on_content):
    content = ''
    fields = []
    size = 0
    while line:
        size += len(line)
        if size > 1024 * 1024 or len(line) > 65536:
            raise InvalidCompletion('翻译响应过大，已保留原文')
        if not active():
            raise ValueError('stream expired')
        line = line.rstrip(b'\r\n')
        if line.startswith(b'data:'):
            fields.append(line[5:].lstrip(b' '))
        elif not line and fields:
            data = b'\n'.join(fields)
            fields.clear()
            if data == b'[DONE]':
                return content
            packet = json.loads(data)
            if 'error' in packet:
                raise ValueError('completion error')
            choices = packet['choices']
            if choices:
                choice = choices[0]
                delta = choice['delta']
                if not isinstance(delta, dict):
                    raise ValueError('invalid completion delta')
                piece = delta.get('content')
                if piece:
                    content += piece
                    on_content(display_text(content, partial=True))
                reason = choice.get('finish_reason')
                if reason == 'stop':
                    return content
                if reason:
                    raise ValueError('incomplete generation')
        line = response.readline(65537)
    raise ValueError('stream ended before completion')
