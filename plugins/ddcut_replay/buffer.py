"""Bounded MPEG-TS segment storage shared by live and replay readers."""
from collections import OrderedDict, deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from itertools import islice
from threading import Condition
from time import monotonic

from .budget import (EVICTION_GRACE_BYTES, EXPORT_OVERLAP_BYTES, MEDIA_BYTES, REPLAY_READ_BYTES,
                     estimate, memory_headroom)


class ReplayReadBusy(Exception):
    """The bounded reserve for in-flight history responses is occupied."""


@dataclass
class Part:
    source: int = 0
    chunks: list = field(default_factory=list)
    size: int = 0
    uploaded: bool = False
    start: float = 0
    end: float = 0
    readers: int = 0
    exporting: bool = False
    in_ring: bool = True


class ReplayBuffer:
    EVICTION_GRACE_SECONDS = 8

    def __init__(self, duration=0, limit=None):
        self._condition = Condition()
        self._parts = OrderedDict()
        self._retired = OrderedDict()
        self._duration = duration
        self._streams = 1
        self._fixed_limit = limit
        self._limit = MEDIA_BYTES if limit is None else limit
        self._check_memory_at = 0
        self._size = 0
        self._retired_bytes = 0
        self._reading_bytes = 0
        self._exporting = False
        self._export_detached_bytes = 0
        self._history_open = False
        self._closed = False
        self._ended = False
        self._rate = 0
        self.end_time = 0
        self._refresh_limit(monotonic())

    def open_part(self, number, *, source=0):
        with self._condition:
            if self._closed or number in self._parts:
                return False
            self._parts[number] = Part(source=source)
            self._condition.notify_all()
            return True

    def append(self, number, chunk):
        with self._condition:
            now = monotonic()
            if now >= self._check_memory_at and self._duration and self._fixed_limit is None:
                self._refresh_limit(now)
            part = self._parts.get(number)
            if part is None or part.uploaded or part.size + len(chunk) > self._limit:
                return False
            part.chunks.append(chunk)
            part.size += len(chunk)
            self._size += len(chunk)
            self._trim()
            self._condition.notify_all()
            return True

    def finish_part(self, number):
        with self._condition:
            if part := self._parts.get(number):
                part.uploaded = True
                if part.end:
                    self._published(part)
            self._condition.notify_all()

    def describe(self, number, start, end):
        with self._condition:
            if (part := self._parts.get(number)) is None or end <= start:
                return
            part.start, part.end = start, end
            if part.uploaded:
                self._published(part)

    def _published(self, part):
        self.end_time = max(self.end_time, part.end)
        rate = round(8 * part.size / (part.end - part.start))
        self._rate = round(self._rate * .8 + rate * .2) if self._rate else rate
        self._trim()

    def set_duration(self, duration, streams=1):
        with self._condition:
            self._streams = max(1, streams)
            self._duration = max(1, duration // self._streams) if duration else 0
            self._refresh_limit(monotonic())
            self._trim()

    def _refresh_limit(self, now):
        self._check_memory_at = now + 1
        if self._fixed_limit is not None:
            self._limit = self._fixed_limit
        elif self._duration:
            headroom = memory_headroom()
            if headroom is None:
                _, expected = estimate(self._duration, self._rate)
                self._limit = max(MEDIA_BYTES // self._streams, expected * 3 // 2)
            else:
                # Prefer the requested age until system memory is under pressure.
                self._limit = max(16_000_000, self._size + headroom // self._streams)
        else:
            self._limit = MEDIA_BYTES // self._streams

    def set_history_open(self, enabled):
        with self._condition:
            self._history_open = enabled and not self._closed
            if not self._history_open:
                self._retired.clear()
                self._retired_bytes = 0

    def _trim(self):
        end = next((part.end for part in reversed(self._parts.values()) if part.uploaded and part.end), 0)
        oldest = end - self._duration if self._duration else 0
        now = monotonic()
        while len(self._parts) > 1:
            first = next(iter(self._parts.values()))
            if (self._size <= self._limit
                    and self._size + self._export_detached_bytes <= self._limit + EXPORT_OVERLAP_BYTES):
                if not self._duration:
                    break
                # A later segment's start bounds an older, unindexed segment.
                first_end = first.end or next((part.start for part in islice(self._parts.values(), 1, None)
                                               if part.end), None)
                if first_end is None or first_end > oldest:
                    break
            number, removed = self._parts.popitem(last=False)
            self._size -= removed.size
            removed.in_ring = False
            if removed.exporting:
                self._export_detached_bytes += removed.size
            if self._history_open and removed.uploaded and removed.end and removed.size <= EVICTION_GRACE_BYTES:
                self._retired[number] = (now, removed)
                self._retired_bytes += removed.size
        self._trim_retired(now)

    def _trim_retired(self, now):
        while self._retired:
            retired_at, _ = next(iter(self._retired.values()))
            if self._retired_bytes <= EVICTION_GRACE_BYTES and now - retired_at < self.EVICTION_GRACE_SECONDS:
                break
            _, (_, removed) = self._retired.popitem(last=False)
            self._retired_bytes -= removed.size

    def history(self):
        with self._condition:
            return (tuple((number, part.start, part.end) for number, part in self._parts.items()
                          if part.uploaded and part.end),
                    self._rate, self._size)

    def discard_incomplete(self):
        with self._condition:
            for number, part in tuple(self._parts.items()):
                if not (part.uploaded and part.end):
                    del self._parts[number]
                    self._size -= part.size
            self._condition.notify_all()

    def discontinuities(self, numbers):
        with self._condition:
            result = set()
            previous = None
            for number in numbers:
                part = self._parts.get(number)
                if part is None and number in self._retired:
                    _, part = self._retired[number]
                if part is not None:
                    if previous is not None and part.source != previous:
                        result.add(number)
                    previous = part.source
            return result

    def bitrate(self):
        with self._condition:
            return self._rate

    def length(self, number):
        with self._condition:
            part = self._parts.get(number)
            return part.size if part is not None and part.uploaded else None

    def begin_export(self):
        """Snapshot complete segments by reference and release each after it is written."""
        with self._condition:
            if self._exporting or self._closed:
                raise RuntimeError('回放缓存不可导出，请稍后重试')
            parts = deque(part for part in self._parts.values() if part.uploaded and part.end)
            if not parts:
                raise RuntimeError('正在缓存，暂时没有可保存的视频')
            size = sum(part.size for part in parts)
            for part in parts:
                part.exporting = True
            self._exporting = True
        return ExportSnapshot(self, parts, size)

    @contextmanager
    def read_part(self, number):
        with self._condition:
            self._trim_retired(monotonic())
            part = self._parts.get(number)
            if part is None and number in self._retired:
                _, part = self._retired[number]
            if part is None or not part.uploaded:
                raise FileNotFoundError(number)
            if not part.readers:
                if self._reading_bytes + part.size > REPLAY_READ_BYTES:
                    raise ReplayReadBusy
                self._reading_bytes += part.size
            part.readers += 1
        try:
            # Uploaded chunks are immutable. Hold their references until the response finishes.
            yield part.size, part.chunks
        finally:
            with self._condition:
                part.readers -= 1
                if not part.readers:
                    self._reading_bytes -= part.size

    def stream(self, *, number=None):
        live = number is None
        with self._condition:
            if live:
                self._condition.wait_for(lambda: self._parts or self._closed or self._ended, timeout=8)
                number = next(reversed(self._parts), None)
        index = 0
        while number is not None:
            with self._condition:
                part = self._parts.get(number)
                if part is None:
                    if not live or self._closed or self._ended or next(iter(self._parts), number) > number:
                        return
                    if not self._condition.wait_for(lambda: (
                            number in self._parts or self._closed or self._ended), timeout=8):
                        return
                    continue
                if index < len(part.chunks):
                    chunk = part.chunks[index]
                    index += 1
                elif part.uploaded:
                    if not live:
                        return
                    number += 1
                    index = 0
                    continue
                else:
                    del part
                    if not self._condition.wait(timeout=8) or self._closed or self._ended:
                        return
                    continue
                del part
            yield chunk

    def end(self):
        with self._condition:
            self._ended = True
            self._condition.notify_all()

    def close(self):
        with self._condition:
            self._closed = True
            self._history_open = False
            detached = (self._parts, self._retired)
            self._parts, self._retired = OrderedDict(), OrderedDict()
            self._size = 0
            self._retired_bytes = 0
            self._rate = 0
            self._condition.notify_all()
            return detached


class ExportSnapshot:
    def __init__(self, ring, parts, size):
        self._ring = ring
        self._parts = parts
        self.size = size

    def write_to(self, output):
        while self._parts:
            part = self._parts[0]
            for chunk in part.chunks:
                output.write(chunk)
            self._release_first()

    def _release_first(self):
        part = self._parts.popleft()
        with self._ring._condition:
            if not part.in_ring:
                self._ring._export_detached_bytes -= part.size
            part.exporting = False

    def close(self):
        if self._ring is None:
            return
        while self._parts:
            self._release_first()
        with self._ring._condition:
            self._ring._exporting = False
        self._ring = None
