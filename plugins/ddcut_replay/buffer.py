"""Bounded MPEG-TS segment storage shared by live and replay readers."""
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass, field
from itertools import islice
from threading import Condition
from time import monotonic

from .budget import EVICTION_GRACE_BYTES, MEDIA_BYTES, REPLAY_READ_BYTES


class ReplayReadBusy(Exception):
    """The bounded reserve for in-flight history responses is occupied."""


@dataclass
class Part:
    chunks: list = field(default_factory=list)
    size: int = 0
    uploaded: bool = False
    start: float = 0
    end: float = 0
    readers: int = 0


class ReplayBuffer:
    EVICTION_GRACE_SECONDS = 8

    def __init__(self, duration=0, limit=MEDIA_BYTES):
        self._condition = Condition()
        self._parts = OrderedDict()
        self._retired = OrderedDict()
        self._duration = duration
        self._limit = limit
        self._size = 0
        self._retired_bytes = 0
        self._reading_bytes = 0
        self._history_open = False
        self._closed = False
        self._ended = False
        self._rate = 0

    def open_part(self, number):
        with self._condition:
            if self._closed or number in self._parts:
                return False
            self._parts[number] = Part()
            self._condition.notify_all()
            return True

    def append(self, number, chunk):
        with self._condition:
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
        rate = round(8 * part.size / (part.end - part.start))
        self._rate = round(self._rate * .8 + rate * .2) if self._rate else rate
        self._trim()

    def set_duration(self, duration):
        with self._condition:
            self._duration = duration
            self._trim()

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
            if self._size <= self._limit:
                if not self._duration:
                    break
                # A later segment's start bounds an older, unindexed segment.
                first_end = first.end or next((part.start for part in islice(self._parts.values(), 1, None)
                                               if part.end), None)
                if first_end is None or first_end > oldest:
                    break
            number, removed = self._parts.popitem(last=False)
            self._size -= removed.size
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

    def length(self, number):
        with self._condition:
            part = self._parts.get(number)
            return part.size if part is not None and part.uploaded else None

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
