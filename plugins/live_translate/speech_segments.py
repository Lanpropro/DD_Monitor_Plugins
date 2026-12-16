"""Bounded VAD audio assembly; snapshots are drafts, only commits reach MT."""
from collections import deque
from dataclasses import dataclass

SAMPLE_RATE = 16000
MAX_SPEECH_SECONDS = 6.0
MIN_SPEECH_SECONDS = 0.15
ONSET_SAMPLES = int(.4 * SAMPLE_RATE)
DRAFT_INTERVAL = 19200


@dataclass(frozen=True)
class SpeechJob:
    segment_id: int
    revision: int
    final: bool
    start: int
    samples: object
    reason: str
    onset_samples: int = 0


class SpeechSegments:
    """Worker-thread state; receives absolute VAD sample positions, owns no model."""
    def __init__(self, np):
        self.np = np
        self.segment_id = 1
        self.reset()

    def reset(self):
        self.audio_history = deque()
        self.fed = 0
        self.samples = self.np.empty(0, dtype=self.np.float32)
        self.start = self.committed_end = 0
        self.revision = 0
        self.last_draft_end = 0
        self.updated_at = None
        self.partial_start = None
        self.segment_id += 1

    def remember(self, waveform):
        self.audio_history.append((self.fed, waveform))
        self.fed += len(waveform)
        # One maximum-length utterance plus its onset and one 1 s input frame.
        oldest = self.fed - int((MAX_SPEECH_SECONDS + 1) * SAMPLE_RATE) - ONSET_SAMPLES
        while self.audio_history and self.audio_history[0][0] + len(self.audio_history[0][1]) <= oldest:
            self.audio_history.popleft()

    def captured_samples(self, job):
        """Use the contiguous capture, including quiet intervals omitted by VAD."""
        end = job.start + len(job.samples)
        if not self.audio_history or self.audio_history[0][0] > job.start or end > self.fed:
            return job.samples
        return self.np.concatenate([chunk[max(0, job.start - offset):end - offset]
                                    for offset, chunk in self.audio_history
                                    if offset < end and offset + len(chunk) > job.start])

    def _job(self, size, final, reason):
        self.revision += 1
        # VAD can start after a quiet initial consonant. Restore original
        # samples up to the previous committed boundary for ASR only.
        begin = max(self.committed_end, self.start - ONSET_SAMPLES)
        lead = [pcm[max(0, begin - offset):self.start - offset]
                for offset, pcm in self.audio_history
                if offset < self.start and offset + len(pcm) > begin]
        samples = self.np.concatenate([*lead, self.samples[:size]])
        onset = len(samples) - size
        job = SpeechJob(self.segment_id, self.revision, final, self.start - onset, samples, reason, onset)
        if final:
            self.start += size
            self.committed_end = self.start
            self.samples = self.samples[size:].copy()
            self.segment_id += 1
            self.revision = 0
            self.last_draft_end = self.start
            if not len(self.samples):
                self.updated_at = None
        else:
            self.last_draft_end = self.start + size
        return job

    def _cut(self):
        limit = int(MAX_SPEECH_SECONDS * SAMPLE_RATE)
        # Prefer a >=80 ms quiet interval in the latter half. A cut never
        # removes its tail; even a poor pause estimate cannot discard speech.
        window = 320
        section = self.samples[:limit].reshape(-1, window)
        energy = self.np.sqrt(self.np.mean(section * section, axis=1))
        threshold = min(0.01, float(self.np.median(energy)) * 0.15)
        best_start = best_size = run_start = run_size = 0
        for index in range(len(energy) // 2, len(energy)):
            if energy[index] <= threshold:
                if not run_size:
                    run_start = index
                run_size += 1
                if run_size > best_size:
                    best_start, best_size = run_start, run_size
            else:
                run_size = 0
        return (best_start + best_size // 2) * window if best_size >= 4 else limit

    def accept(self, start, samples, *, finished, now, keep_open=False):
        jobs = []
        end = start + len(samples)
        accepted_end = self.start + len(self.samples) if len(self.samples) else self.committed_end
        forced = len(samples) >= int((MAX_SPEECH_SECONDS - 0.05) * SAMPLE_RATE)
        pause = finished and not forced and not keep_open
        # A live VAD snapshot includes still-unconfirmed trailing audio. Its
        # finalized span can retract that tail once silence has been verified.
        if finished and start == self.partial_start:
            if self.start < end < accepted_end:
                self.samples = self.samples[:end - self.start]
                self.last_draft_end = min(self.last_draft_end, end)
                accepted_end = end
            self.partial_start = None
        if end <= accepted_end:
            if keep_open and len(self.samples):
                self.updated_at = now
            if pause and end == accepted_end and len(self.samples) >= 19200:
                return [self._job(len(self.samples), True, 'pause')]
            return jobs
        self.partial_start = None if finished else start
        if len(self.samples) and start - accepted_end > SAMPLE_RATE:
            jobs.append(self._job(len(self.samples), True, 'gap'))
        if not len(self.samples):
            self.start = max(start, self.committed_end)
        accepted_end = self.start + len(self.samples)
        gap = max(0, start - accepted_end)
        offset = max(0, accepted_end - start)
        self.samples = self.np.concatenate((self.samples, self.np.zeros(gap, dtype=self.np.float32),
                                            samples[offset:]))
        self.updated_at = now
        while len(self.samples) >= int(MAX_SPEECH_SECONDS * SAMPLE_RATE):
            jobs.append(self._job(self._cut(), True, 'max_wait'))
        if pause and len(self.samples) >= int(1.2 * SAMPLE_RATE):
            jobs.append(self._job(len(self.samples), True, 'pause'))
        elif not jobs and len(self.samples) and not keep_open:
            # A long draft immediately before a mandatory final would decode
            # almost all the same audio twice while incoming PCM backs up.
            draft_due = self.start + len(self.samples) - self.last_draft_end >= DRAFT_INTERVAL
            near_limit = len(self.samples) >= int(MAX_SPEECH_SECONDS * SAMPLE_RATE) - DRAFT_INTERVAL
            if not near_limit and (finished or draft_due):
                jobs.append(self._job(len(self.samples), False, 'short_hold' if finished else 'speech'))
        return jobs

    def poll(self, now):
        if len(self.samples) and self.updated_at is not None and now - self.updated_at >= 1.0:
            return [self._job(len(self.samples), True, 'hold_limit')]
        return []
