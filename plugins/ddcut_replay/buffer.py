"""Bounded MPEG-TS segment storage shared by live and replay readers."""
from collections import OrderedDict
from dataclasses import dataclass, field
from threading import Condition

from .budget import MEDIA_BYTES


@dataclass
class Part:
    chunks: list = field(default_factory=list)
    size: int = 0
    uploaded: bool = False
    start: float = 0
    end: float = 0


class ReplayBuffer:
    def __init__(self, duration=0, limit=MEDIA_BYTES):
        self._condition = Condition()
        self._parts = OrderedDict()
        self._duration = duration
        self._limit = limit
        self._size = 0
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

    def _trim(self):
        end = next((part.end for part in reversed(self._parts.values()) if part.uploaded and part.end), 0)
        oldest = end - self._duration if self._duration else 0
        while len(self._parts) > 1:
            first = next(iter(self._parts.values()))
            if self._size <= self._limit and (not first.end or first.end > oldest):
                break
            _, removed = self._parts.popitem(last=False)
            self._size -= removed.size

    def history(self):
        with self._condition:
            return (tuple((number, part.start, part.end) for number, part in self._parts.items()
                          if part.uploaded and part.end),
                    self._rate, self._size)

    def length(self, number):
        with self._condition:
            part = self._parts.get(number)
            return part.size if part is not None and part.uploaded else None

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
            self._parts.clear()
            self._size = 0
            self._rate = 0
            self._condition.notify_all()
