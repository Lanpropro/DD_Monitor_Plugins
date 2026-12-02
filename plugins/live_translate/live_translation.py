"""One room's bounded translation queue and independently delivered captions."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from functools import partial
from threading import Condition, Thread
from time import monotonic

from .translation import translate


class LiveTranslation:
    def __init__(self, api_key, on_update=None, *, playback_position=None):
        self.api_key = api_key
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='live-translation')
        self.pending = deque()
        self.recent = deque(maxlen=3)
        self.context_epoch = 0
        self.generation = 0
        self.future = None
        self.active = None
        self.next_preview_at = 0.0
        self._changed = Condition()
        self._on_update = on_update
        self._playback_position = playback_position
        self._delivery = None
        self._closed = False

    def reset(self):
        with self._changed:
            self.generation += 1
            self.pending.clear()
            self.recent.clear()
            self.active = None
            self._changed.notify()

    def clear_context(self):
        # A gap ends the prompt context. Recent same-room words may still
        # corroborate a question locally, without being sent to the endpoint.
        self.context_epoch += 1

    def close(self):
        with self._changed:
            self._closed = True
            self.reset()
        if self._delivery is not None:
            self._delivery.join()
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.api_key = ''

    def enqueue(self, caption, options, current, *, epoch=0):
        if not options.endpoint or options.translation_mode == 'original':
            return
        with self._changed:
            if self._closed:
                return
            dropped = self._enqueue(caption, options, current, epoch)
            if self._on_update and self._delivery is None:
                self._delivery = Thread(target=self._deliver, name='live-translation-delivery', daemon=True)
                self._delivery.start()
            self._changed.notify()
            return dropped

    def _enqueue(self, caption, options, current, epoch):
        generation = self.generation
        now = monotonic()
        context = tuple(text[:128] for epoch, _, text in self.recent if epoch == self.context_epoch)[-2:]
        question_evidence = tuple(text for _, when, text in self.recent if now - when <= 30)
        operation = partial(translate, caption['text'], context=context,
                            question_evidence=question_evidence,
                            current=lambda: generation == self.generation and current())
        self.recent.append((self.context_epoch, now, caption['text']))
        dropped = self.pending.popleft()[0] if len(self.pending) == 2 else None
        self.pending.append((caption, operation, options, current, epoch, now))
        self._start_next()
        if dropped is not None:
            return dict(event='translation_skipped', segment_id=dropped['segment_id'],
                        revision=dropped['revision'], reason='backlog')

    @staticmethod
    def _request(operation):
        details = {}
        began = monotonic()
        translated, warning = operation(diagnostics=details)
        return translated, warning, details, monotonic() - began

    def poll(self):
        with self._changed:
            return self._poll()

    def _deliver(self):
        with self._changed:
            while not self._closed:
                self._poll()
                # Sleep indefinitely between utterances. While one is active,
                # service previews and deadlines independently of native ASR.
                self._changed.wait(.05 if self.active is not None or self.pending else None)

    def _poll(self):
        update = None
        if self.active is not None:
            caption, started, timeout, current, previews, epoch, budget_source, queue_ms = self.active
            now = monotonic()
            if self.future.done() or now - started >= timeout:
                translated, warning, details, elapsed = '', '', {}, timeout
                if self.future.done():
                    try:
                        translated, warning, details, elapsed = self.future.result()
                    except Exception:
                        warning = '翻译请求失败，当前句保留原文'
                timed_out = elapsed >= timeout or details.get('timed_out', False)
                if timed_out:
                    translated, warning = '', '翻译超过等待上限，当前句保留原文'
                if current():
                    update = dict(event='translation', segment_id=caption['segment_id'],
                                  revision=caption['revision'], text=caption['text'], translated=translated,
                                  warning=warning, has_translation=bool(translated),
                                  translation_ms=round(elapsed * 1000, 1), asr_ms=caption['asr_ms'],
                                  translation_budget_ms=round(timeout * 1000, 1), translation_queue_ms=queue_ms,
                                  translation_budget_source=budget_source, translation_timed_out=timed_out,
                                  translation_attempts=details.get('attempts', 0),
                                  quality_reasons=details.get('reasons', []))
                self.active = None
            elif previews and now >= self.next_preview_at and current():
                self.next_preview_at = now + 0.1
                update = dict(event='translation_partial', segment_id=caption['segment_id'],
                              revision=caption['revision'], text=caption['text'], translated=previews.pop())
        if update is not None and 'speech_pts' in caption:
            update['speech_pts'] = caption['speech_pts']
            update['caption_generation'] = caption.get('caption_generation', 0)
        self._start_next()
        if update is not None and self._on_update is not None:
            self._on_update(epoch, update)
            return None
        return update

    def _budget(self, caption, options):
        if (not options.playback_delay or options.translation_mode != 'local' or 'speech_pts' not in caption
                or self._playback_position is None):
            return options.timeout, 'configured'
        if self.pending:
            return options.timeout, 'backlog'
        clock = self._playback_position()
        if clock is None:
            return options.timeout, 'configured'
        position, source = clock
        remaining = caption['speech_pts'] - position
        return max(options.timeout, min(options.playback_delay, remaining)), source

    def _start_next(self):
        if self.active is not None or self.future is not None and not self.future.done():
            return
        while self.pending:
            caption, operation, options, current, epoch, enqueued = self.pending.popleft()
            if current():
                # Reset or timeout detaches this request's mailbox even if its network read finishes later.
                previews = deque(maxlen=1)
                timeout, source = self._budget(caption, options)
                if timeout != options.timeout:
                    options = replace(options, timeout=timeout)
                self.next_preview_at = 0.0
                started = monotonic()
                operation = partial(operation, options, self.api_key, on_partial=previews.append)
                if options.playback_delay and options.translation_mode == 'local':
                    operation = partial(operation, request_deadline=started + timeout)
                queue_ms = round((started - enqueued) * 1000, 1)
                self.active = caption, started, timeout, current, previews, epoch, source, queue_ms
                self.future = self.pool.submit(self._request, operation)
                return
