"""Text-only translation through a local or online compatible endpoint."""
import json
import time
from http.client import HTTPException
from collections import deque
from functools import partial
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, TimeoutError
try:
    from .text_policy import clean_translation, repeats_context, translation_matches
    from .prompt_policy import (CONTEXT_RULE, direct_local_japanese, direct_local_korean,
                                hy_korean_instruction, local_context, translation_prompt, translation_source,
                                translation_terms)
    from .quality_policy import repetitive
    from .translation_response import InvalidCompletion, display_text, read_completion
except ImportError:
    from text_policy import clean_translation, repeats_context, translation_matches
    from prompt_policy import (CONTEXT_RULE, direct_local_japanese, direct_local_korean,
                               hy_korean_instruction, local_context, translation_prompt, translation_source,
                               translation_terms)
    from quality_policy import repetitive
    from translation_response import InvalidCompletion, display_text, read_completion


class TranslationSlot:
    """One request in flight; deadline expiry never adds another queued request."""
    def __init__(self, options, api_key='', operation=None):
        self.options = options
        self.api_key = api_key
        self.operation = operation
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='text-translation')
        self.future = None
        self.context = deque(maxlen=2)
        self.current = None
        self.review = {}

    def reset(self):
        self.context.clear()
        self.review = {}

    def run(self, text):
        self.review = {}
        if self.options.translation_mode == 'original':
            return '', '仅显示识别原文'
        if not self.options.endpoint:
            return '', '未配置翻译接口，仅显示原文'
        if self.future is not None and not self.future.done():
            return '', '上一条翻译请求尚未结束，当前句保留原文'
        details = {}
        operation = self.operation or partial(translate, context=tuple(self.context), current=self.current,
                                               diagnostics=details)
        self.future = self.pool.submit(operation, text, self.options, self.api_key)
        self.context.append(text[:128])
        try:
            return self.future.result(timeout=self.options.timeout)
        except TimeoutError:
            return '', '翻译超过等待上限，当前句保留原文'
        finally:
            self.review = dict(attempts=details.get('attempts', 0), reasons=tuple(details.get('reasons', ())))

    def close(self):
        self.reset()
        self.pool.shutdown(wait=False, cancel_futures=True)


def translate(text, options, api_key='', opener=None, context=(), *, current=None, diagnostics=None,
              on_partial=None, question_evidence=(), request_deadline=None):
    review = diagnostics if diagnostics is not None else {}
    review.update(attempts=0, reasons=[])
    if not options.endpoint:
        return '', '未配置翻译接口，仅显示原文'
    terms = translation_terms(options, text, context)
    allow_source_noun = direct_local_japanese(options)
    allow_source_acronym = direct_local_korean(options)
    source = translation_source(options, text, question_evidence, terms)
    hy_instruction = hy_korean_instruction(options, terms)
    prompt = hy_instruction or translation_prompt(options, context, terms, source=source)
    body = {
        'model': options.model,
        'messages': [
            {'role': 'system', 'content': prompt},
            {'role': 'user', 'content': source},
        ],
        'temperature': 0,
        'max_tokens': 256,
        'stream': on_partial is not None,
    }
    retry_instruction = f'必须改写为{options.target_language}，不得返回原文或说明文字。只输出译文。'
    retry_rule = retry_instruction + '只翻译当前句一次，不重复前文或续写。'
    instructions = (prompt, prompt.removesuffix('/no_think'), retry_instruction, retry_rule,
                    '只翻译当前句一次，不重复前文或续写。')
    if hy_instruction:
        # The single user message can include multiple lines before the
        # source. Suppress echoes even while one of those lines is streaming.
        instructions += tuple(line for line in prompt.splitlines() if line)
    headers = {'Content-Type': 'application/json'}
    if hy_instruction:
        body['messages'] = [{'role': 'user', 'content': prompt + '\n\n' + source}]
        body.update(top_k=20, top_p=.6, repeat_penalty=1.05, temperature=.7, seed=42)
    elif options.translation_mode == 'local':
        body['chat_template_kwargs'] = {'enable_thinking': False}
    if api_key:
        headers['Authorization'] = 'Bearer ' + api_key
    if opener is None:
        opener = (urllib.request.build_opener(urllib.request.ProxyHandler({})).open
                  if options.translation_mode == 'local' else urllib.request.urlopen)
    deadline = request_deadline if request_deadline is not None else time.monotonic() + options.timeout
    previewed = ''

    def active():
        return time.monotonic() < deadline and (current is None or current())

    def rejection(content):
        if not content:
            return 'empty_translation'
        if hy_instruction and any(rule in content for rule in instructions):
            return 'instruction_echo'
        if content in instructions or (CONTEXT_RULE in prompt and CONTEXT_RULE in content and CONTEXT_RULE not in text):
            return 'instruction_echo'
        if options.translation_mode == 'local' and repeats_context(content, text, local_context(context)):
            return 'context_echo'
        if not translation_matches(content, text, options.target_language, terms,
                                   allow_source_noun=allow_source_noun, allow_source_acronym=allow_source_acronym):
            return 'wrong_language'
        if repetitive(content) and not repetitive(text):
            return 'repeated_translation'
        return ''

    def preview(content):
        nonlocal previewed
        content = clean_translation(content, text)
        if rejection(content) or any(rule.startswith(content) for rule in instructions):
            content = ''
        if content != previewed:
            previewed = content
            on_partial(content)

    try:
        while active() and len(review['reasons']) < 2:
            request = urllib.request.Request(
                options.endpoint.rstrip('/') + '/chat/completions',
                data=json.dumps(body, ensure_ascii=False).encode('utf-8'), headers=headers)
            review['attempts'] += 1
            try:
                with opener(request, timeout=max(0.001, deadline - time.monotonic())) as response:
                    raw = read_completion(response, preview if body['stream'] else None, active)
            except urllib.error.HTTPError as error:
                # Retry without streaming only if the service rejects this parameter.
                with error:
                    if (body['stream'] and error.code in (400, 415, 422, 501)
                            and b'stream' in error.read(4096).lower()):
                        body['stream'] = False
                        continue
                raise
            if not active():
                break
            content = clean_translation(display_text(raw), text)
            reason = rejection(content)
            if not reason:
                previewed = ''  # The caller replaces the preview with this reviewed final.
                return content, ''
            if previewed:
                preview('')
            review['reasons'].append(reason)
            if hy_instruction:
                body['messages'][0]['content'] = retry_rule + '\n' + prompt + '\n\n' + source
            else:
                body['messages'][0]['content'] += '\n' + retry_rule
        return '', '译文未满足目标语言或正文要求，当前句仅显示原文'
    except urllib.error.HTTPError as error:
        return '', f'翻译接口 HTTP {error.code}，已保留原文'
    except InvalidCompletion as error:
        return '', str(error)
    except (HTTPException, OSError, ValueError, KeyError, IndexError, TypeError):
        # URLs, response bodies and credentials are deliberately not logged.
        return '', '翻译超时或响应无效，已保留原文'
    finally:
        if request_deadline is not None and time.monotonic() >= request_deadline:
            review['timed_out'] = True
        if previewed:
            on_partial('')
