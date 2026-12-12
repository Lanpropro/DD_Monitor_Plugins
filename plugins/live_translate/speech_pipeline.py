"""Worker-thread VAD jobs and finalized-only translation; Qt stays in Session."""
import time
from collections import deque

try:
    from .japanese_intonation import restore_negative_question
    from .speech_segments import DRAFT_INTERVAL, MIN_SPEECH_SECONDS, SAMPLE_RATE, SpeechSegments
    from .quality_policy import improves_recognition, recognition_issues, unrelated_korean_expansion
except ImportError:
    from japanese_intonation import restore_negative_question
    from speech_segments import DRAFT_INTERVAL, MIN_SPEECH_SECONDS, SAMPLE_RATE, SpeechSegments
    from quality_policy import improves_recognition, recognition_issues, unrelated_korean_expansion


class SpeechPipeline:
    def __init__(self, options, np, vad, recognizer, decode_lock, translator, *, pending_seconds=None):
        self.options, self.np, self.vad = options, np, vad
        self.recognizer, self.decode_lock, self.translator = recognizer, decode_lock, translator
        self.segments = SpeechSegments(np)
        self.vad_tail = np.empty(0, dtype=np.float32)
        self.cached = None
        self.previous = deque(maxlen=2)
        self.pending_seconds = pending_seconds
        self._media_origin = None

    def reset(self, options=None):
        if options is not None:
            self.options = options
            if self.translator is not None:
                self.translator.options = options
        self.vad.reset()
        self.vad_tail = self.np.empty(0, dtype=self.np.float32)
        if self.translator is not None:
            self.translator.reset()
        self.segments.reset()
        self._media_origin = None
        self.cached = None
        self.previous.clear()

    def _unfinished(self, segment_start, sample_count):
        """Only a recent draft near this VAD endpoint may defer a short clause."""
        if self.options.source_language not in ('韩语', 'Korean') or not self.cached:
            return False
        (identifier, start, size), draft, _ = self.cached
        end = segment_start + sample_count
        if (identifier != self.segments.segment_id or self.segments.partial_start != segment_start
                or start + size <= segment_start or end - start > 3 * DRAFT_INTERVAL
                or abs(end - start - size) > DRAFT_INTERVAL // 2):
            return False
        # Preserve explicit questions and exclamations. These endings can link
        # clauses, so allow the existing short-hold timer to await continuation.
        return draft.rstrip('.。… ').endswith(('는지', '은지', '는데', '은데', '어서', '아서', '에서', '지만', '려고', '면서'))

    def feed(self, waveform, *, first_sample=None):
        now = time.monotonic()
        if not self.segments.fed:
            self._media_origin = first_sample
        self.segments.remember(waveform)
        # Silero uses 512-sample windows at 16 kHz. Its reported endpoints
        # also depend on the size of each push, so normalize FFmpeg pipe reads.
        pcm = self.np.concatenate((self.vad_tail, waveform)) if len(self.vad_tail) else waveform
        complete = len(pcm) // 512 * 512
        for offset in range(0, complete, 512):
            self.vad.accept_waveform(pcm[offset:offset + 512])
        self.vad_tail = pcm[complete:].copy()
        jobs = []
        while not self.vad.empty():
            segment = self.vad.front
            samples = self.np.array(segment.samples, dtype=self.np.float32)
            jobs += self.segments.accept(segment.start, samples, finished=True, now=now,
                                         keep_open=self._unfinished(segment.start, len(samples)))
            self.vad.pop()
        if self.vad.is_speech_detected():
            segment = self.vad.current_segment
            jobs += self.segments.accept(segment.start, self.np.array(segment.samples, dtype=self.np.float32),
                                         finished=False, now=now)
        return jobs + self.poll()

    def poll(self):
        return self.segments.poll(time.monotonic())

    def process(self, job, current, can_review=lambda: True):
        try:
            from .recognition import recognize
        except ImportError:
            from recognition import recognize
        if not current():
            return None
        if not job.final and not can_review():
            return None
        korean = self.options.source_language in ('韩语', 'Korean')
        # A cut to digital silence can trip VAD. Do not transcribe the
        # leading context alone, even when that context has room noise.
        if korean and not self.np.any(job.samples[job.onset_samples:]):
            return None
        # Late growing snapshots re-decode the entire utterance and can starve
        # the next sentence. Keep early previews and always decode the final.
        if (korean and not job.final and job.reason == 'speech'
                and len(job.samples) >= 3 * DRAFT_INTERVAL
                and self.cached and self.cached[0][0] == job.segment_id and self.cached[1]):
            return None
        # A forced cut can leave only a few milliseconds at the end of
        # speech. Allow continuation first, but never decode this tail alone.
        if (job.reason in ('short_hold', 'hold_limit', 'gap') and not job.onset_samples
                and len(job.samples) < MIN_SPEECH_SECONDS * SAMPLE_RATE):
            return None
        process_started = time.monotonic()
        key = (job.segment_id, job.start, len(job.samples))
        # A fresh onset gives the long utterance its own acoustic context.
        # Continuations starting mid-word keep the original VAD assembly.
        continuous = korean and job.reason == 'max_wait' and job.onset_samples > 0
        waveform = self.segments.captured_samples(job) if continuous else job.samples
        cached = not continuous and self.cached is not None and self.cached[0] == key
        if cached:
            _, text, _asr_ms = self.cached
            asr_ms = 0
        else:
            began = time.monotonic()
            with self.decode_lock:
                if not current():
                    return None
                text = recognize(self.recognizer, waveform, self.options.source_language)
            asr_ms = (time.monotonic() - began) * 1000
            previous_decode = self.cached
            self.cached = (key, text, asr_ms)
            # Preserve the decode for an identical final, even if this interim rewrite is withheld.
            if (not job.final and korean
                    and previous_decode and previous_decode[0][:2] == key[:2]
                    and unrelated_korean_expansion(text, previous_decode[1], len(job.samples) / 16000)):
                return None
        if not current():
            return None
        reasons, attempts, skipped = [], 0, ''
        if job.final:
            seconds = len(job.samples) / 16000
            previous = tuple(self.previous)
            language = self.options.source_language
            reasons = recognition_issues(text, seconds, previous, language)
            if reasons:
                confirmed_span = 'irregular_japanese_inflection' in reasons and job.onset_samples > 0
                # Estimate a short second listen from this utterance's own first decode.
                estimate = self.cached[2] / 1000 * (1 - job.onset_samples / len(job.samples)) if confirmed_span else 0
                capacity = can_review()
                if not capacity and confirmed_span and seconds <= 2 and self.pending_seconds is not None:
                    waiting = self.pending_seconds()
                    capacity = waiting <= .6 and waiting + estimate < 1
                if not capacity:
                    skipped = 'backlog'
                elif time.monotonic() - process_started + estimate >= 1.0:
                    skipped = 'deadline'
                elif not self.decode_lock.acquire(blocking=False):
                    skipped = 'shared_model_busy'
                else:
                    began = time.monotonic()
                    try:
                        if not current():
                            return None
                        attempts = 1
                        if confirmed_span:
                            samples = job.samples[job.onset_samples:]  # Entire confirmed VAD span.
                        else:
                            samples = self.np.pad(waveform, (1600, 1600))
                        candidate = recognize(self.recognizer, samples, language)
                    finally:
                        self.decode_lock.release()
                    asr_ms += (time.monotonic() - began) * 1000
                    if time.monotonic() - process_started >= 1.0:
                        skipped = 'deadline'
                    elif improves_recognition(candidate, reasons, seconds, previous, language):
                        text = candidate
            if not current():
                return None
            if text:
                if job.reason != 'max_wait':
                    text = restore_negative_question(text, job.samples, self.np, self.options.source_language)
                self.previous.append(text)
        if not text and not job.final:
            return None
        began = time.monotonic()
        translated, warning = '', ''
        if self.translator is not None and job.final and text:
            self.translator.current = current
            translated, warning = self.translator.run(text)
        if not current():
            return None
        review = getattr(self.translator, 'review', {}) if job.final and text else {}
        result = dict(event=('caption' if text else 'quality_review') if job.final else 'draft',
                    phase='final' if job.final else 'draft',
                    segment_id=job.segment_id, revision=job.revision, boundary=job.reason,
                    text=text, translated=translated, warning=warning if text else '识别未返回正文，已保留上一条字幕',
                    has_translation=bool(translated), asr_cached=cached,
                    quality_reasons=reasons + list(review.get('reasons', ())),
                    asr_review_attempts=attempts, asr_review_skipped=skipped,
                    translation_attempts=review.get('attempts', 0),
                    audio_start=job.start / 16000, audio_seconds=len(job.samples) / 16000,
                    asr_ms=round(asr_ms, 1), translation_ms=round((time.monotonic() - began) * 1000, 1))
        if self._media_origin is not None:
            result['speech_pts'] = (self._media_origin + job.start + job.onset_samples) / 16000
        return result
