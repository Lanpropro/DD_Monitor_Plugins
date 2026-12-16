"""Original encoded video history and bounded, asynchronous native pictures."""
from __future__ import annotations

from collections import deque, OrderedDict
from contextlib import contextmanager
from bisect import bisect_right
from itertools import islice
from dataclasses import dataclass, replace
import threading
import time

from PySide6.QtGui import QImage

try:
    import av
    from av.video.reformatter import VideoReformatter
except ImportError:
    av = None
    VideoReformatter = None

from .engine import History, RATE, np
from .replay_cache import DiskAudioRing, PacketStore
from .diagnostics import FrameCadence, StageTimings


class StreamInput:
    """Windows subprocess pipes advertise seek() but cannot actually seek."""

    def __init__(self, pipe, on_first_read=None):
        self.pipe = pipe
        self.on_first_read = on_first_read

    def read(self, size):
        data = self.pipe.read(size)
        if data and self.on_first_read is not None:
            callback, self.on_first_read = self.on_first_read, None
            callback()
        return data


_conversion = threading.local()


def reformat_frame(frame, **options):
    # Analysis alternates a few small gray sizes. Reconfiguring one scaler
    # repeatedly rebuilds swscale's automatic worker pools.
    if options.get('format') == 'gray':
        options.setdefault('threads', 1)
    if not hasattr(_conversion, 'reformatters'):
        _conversion.reformatters = OrderedDict()
    cache = _conversion.reformatters
    key = (frame.width, frame.height, frame.format.name, tuple(sorted(options.items())))
    converter = cache.pop(key, None)
    if converter is None:
        converter = VideoReformatter()
    cache[key] = converter
    while len(cache) > 4:
        cache.popitem(last=False)
    return converter.reformat(frame, **options)


def image_from_frame(frame, timings=None, width=None):
    started = time.perf_counter()
    size = {} if width is None else dict(width=min(width, frame.width), height=max(1, round(frame.height * min(width, frame.width) / frame.width)), threads=1)
    rgb = reformat_frame(frame, format="bgra", **size)
    if timings is not None:
        timings.record('display_bgra_convert', time.perf_counter() - started)
    started = time.perf_counter()
    plane = rgb.planes[0]
    if np is None:
        image = QImage(bytes(plane), rgb.width, rgb.height, plane.line_size, QImage.Format_ARGB32).copy()
    else:
        image = QImage(rgb.width, rgb.height, QImage.Format_ARGB32)
        source = np.frombuffer(plane, dtype=np.uint8).reshape(rgb.height, plane.line_size)
        target = np.frombuffer(image.bits(), dtype=np.uint8).reshape(rgb.height, image.bytesPerLine())
        target[:, :rgb.width * 4] = source[:, :rgb.width * 4]
    if timings is not None:
        timings.record('display_image_copy', time.perf_counter() - started, payload_bytes=rgb.width * rgb.height * 4)
    return image


@dataclass(frozen=True)
class EncodedPacket:
    sequence: int
    data: bytes
    pts: int | None
    dts: int | None
    duration: int
    time_base: object
    keyframe: bool

    @property
    def time(self):
        return float((self.pts if self.pts is not None else self.dts or 0) * self.time_base)

    def decode_packet(self):
        packet = av.Packet(bytes(self.data))
        packet.pts, packet.dts = self.pts, self.dts
        packet.duration, packet.time_base = self.duration, self.time_base
        return packet


@contextmanager
def recording_template(history, container):
    with history.lock:
        history.stream_template = container.streams.video[0]
    try:
        yield
    finally:
        with history.lock:
            history.stream_template = None


class VideoHistory(History):
    """Retain complete GOPs under the existing time/byte limits, without JPEG."""

    def __init__(self, disk_cache=False, analysis_seconds=60, **kwargs):
        if disk_cache:
            kwargs['audio_factory'] = DiskAudioRing
        super().__init__(**kwargs)
        self.analysis_seconds = analysis_seconds
        self.packet_store = PacketStore() if disk_cache else None
        self.packets = deque()
        self.keyframes = deque()
        self.codec = None
        self.stream_template = None
        self.video_size = (0, 0)
        self.sequence = 0
        self.received_frames = 0
        self._packet_rate = deque(maxlen=10)
        self.details = deque()
        self.pending_frames = deque()
        self.previous = None
        self.retained = ()
        self.intervals = deque()

    def _track(self, timestamp):
        if not self.intervals or timestamp - self.intervals[-1][1] > .25:
            self.intervals.append([timestamp, timestamp])
        else:
            self.intervals[-1][1] = timestamp

    def segment_at(self, timestamp, *, include_retained=True):
        previous = self.previous
        for segment in (previous, self, *(self.retained if include_retained else ())):
            if segment is not None:
                bounds = segment.bounds()
                if bounds and bounds[0] <= timestamp <= bounds[1] + .05:
                    return segment
        return None

    def bounds_at(self, timestamp, minimum_duration=0.):
        segment = self.segment_at(timestamp, include_retained=not minimum_duration)
        if segment is not None and segment is not self:
            retained = segment._local_bounds_at(timestamp, minimum_duration)
            if retained is not None or not minimum_duration:
                return retained
        return self._local_bounds_at(timestamp, minimum_duration)

    def replay_bounds_at(self, timestamp):
        segment = self.segment_at(timestamp)
        return (segment, segment._local_bounds_at(timestamp)) if segment is not None else (None, None)

    def _local_bounds_at(self, timestamp, minimum_duration=0.):
        with self.lock:
            bounds = super().bounds()
            if bounds is None:
                return None
            while self.intervals and self.intervals[0][1] < bounds[0]:
                self.intervals.popleft()
            for start, end in self.intervals:
                if (timestamp <= end + .05
                        and min(end, bounds[1]) - max(start, bounds[0]) >= minimum_duration):
                    return max(start, bounds[0]), min(end, bounds[1])
            return None if minimum_duration else bounds

    def frame_at(self, timestamp):
        segment = self.segment_at(timestamp)
        return (segment or self)._local_frame_at(timestamp)

    def _local_frame_at(self, timestamp):
        bounds = self._local_bounds_at(timestamp)
        if bounds is None or not bounds[0] <= timestamp <= bounds[1] + .05:
            return None
        with self.lock:
            index = bisect_right(self.frames, (timestamp, float('inf'))) - 1
            return self.frames[index] if index >= 0 else None

    def pcm_at(self, timestamp, frames):
        if self.retained:
            return self._retained_pcm_at(timestamp, frames)
        segment = self.segment_at(timestamp)
        if segment is not None and segment is not self:
            return History.pcm_at(segment, timestamp, frames)
        return super().pcm_at(timestamp, frames)

    def _retained_pcm_at(self, timestamp, frames):
        remaining = [(0, frames)]
        output = None
        previous = self.previous
        for segment in (previous, self, *self.retained):
            if segment is None or segment.origin is None:
                continue
            audio = segment.audio
            offset = round((timestamp - segment.origin) * RATE)
            begin, end = max(0, audio.end - audio.capacity) - offset, audio.end - offset
            if output is None and begin <= 0 and end >= frames:
                return audio.read(offset, frames)
            uncovered = []
            for first, last in remaining:
                start, stop = max(first, begin), min(last, end)
                if stop <= start:
                    uncovered.append((first, last))
                    continue
                if output is None:
                    output = bytearray(frames * 4)
                output[start * 4:stop * 4] = audio.read(offset + start, stop - start)
                if first < start:
                    uncovered.append((first, start))
                if stop < last:
                    uncovered.append((stop, last))
            remaining = uncovered
            if not remaining:
                break
        return bytes(output) if output is not None else bytes(frames * 4)

    def trim_bytes(self, limit, *, before=None):
        with self.lock:
            origin = self.origin or 0
            while self.packets and (self.byte_size > limit or
                                    before is not None and origin + self.packets[0].time < before):
                self.byte_size -= len(self.packets.popleft().data)
                while self.packets and not self.packets[0].keyframe:
                    self.byte_size -= len(self.packets.popleft().data)
            first = self.packets[0].time + origin if self.packets else float('inf')
            self._trim_keyframes()
            while self.frames and self.frames[0][0] < first:
                self.frames.popleft()

    def _trim_keyframes(self):
        first = self.packets[0].sequence if self.packets else float('inf')
        while self.keyframes and self.keyframes[0].sequence < first:
            self.keyframes.popleft()

    def _trim_retained(self, now):
        before = now - self.seconds
        budget = max(0, self.byte_limit - self.byte_size)
        kept = []
        for segment in self.retained:
            bounds = segment.bounds()
            if bounds is None or bounds[1] < before:
                continue
            if segment.byte_size > budget or bounds[0] < before:
                segment.trim_bytes(budget, before=before)
            if segment.byte_size:
                budget -= segment.byte_size
                kept.append(segment)
        if self.previous is not None and self.previous not in kept:
            self.previous.trim_bytes(budget, before=before)
        self.retained = tuple(kept)

    def set_origin(self, origin):
        with self.lock:
            self.origin = origin
            self.frames.extend((origin + pts, pts) for pts in self.pending_frames)
            for timestamp, _pts in self.frames:
                self._track(timestamp)
            self.pending_frames.clear()
            self.samples = deque(replace(sample, time=origin + sample.time) for sample in self.samples)
            self.details = deque(replace(sample, time=origin + sample.time) for sample in self.details)

    def snapshots(self):
        return super().snapshots() if self.origin is not None else []

    def recent_video_rate(self):
        with self.lock:
            complete = tuple(self._packet_rate)[1:-1]
        return sum(size for _, size in complete) / len(complete) if len(complete) >= 3 else None

    def append_packet(self, packet):
        data = bytes(packet)
        if self.packet_store is not None:
            data = self.packet_store.append(data)
        with self.lock:
            record = EncodedPacket(self.sequence, data, packet.pts, packet.dts,
                                   packet.duration, packet.time_base, packet.is_keyframe)
            self.sequence += 1
            if not self.packets and not record.keyframe:
                return
            self.packets.append(record)
            if record.keyframe:
                self.keyframes.append(record)
            size = len(record.data)
            self.byte_size += size
            if record.dts is not None or record.pts is not None:
                second = int((record.dts if record.dts is not None else record.pts) * record.time_base)
                samples = self._packet_rate
                if samples and abs(second - samples[-1][0]) > 1:
                    samples.clear()
                if samples and second <= samples[-1][0]:
                    bucket, count = samples.pop()
                    samples.append((bucket, count + size))
                else:
                    samples.append((second, size))
            if self.retained:
                self._trim_retained(time.monotonic())
            elif self.previous is not None:
                self.previous.trim_bytes(max(0, self.byte_limit - self.byte_size))
            while self.packets and (self.byte_size > self.byte_limit or
                                    record.time - self.packets[0].time > self.seconds):
                self.byte_size -= len(self.packets.popleft().data)
                # A decoder cannot start in the middle of an inter-frame GOP.
                while self.packets and not self.packets[0].keyframe:
                    self.byte_size -= len(self.packets.popleft().data)
            first = self.packets[0].time if self.packets else float("inf")
            self._trim_keyframes()
            if self.origin is None:
                while self.pending_frames and self.pending_frames[0] < first:
                    self.pending_frames.popleft()
            else:
                first += self.origin
                while self.frames and self.frames[0][0] < first:
                    self.frames.popleft()

    def append(self, timestamp, pts, sample=None):
        with self.lock:
            if self.packets and pts >= self.packets[0].time:
                if self.origin is None:
                    self.pending_frames.append(pts)
                else:
                    self.frames.append((timestamp, pts))
                    self._track(timestamp)
            self.received_frames += 1
            if sample is not None:
                self.samples.append(sample)
            while self.samples and timestamp - self.samples[0].time > self.analysis_seconds:
                self.samples.popleft()

    def packet_range(self, sequence, target):
        with self.lock:
            if not self.packets or self.codec is None:
                return None
            reset = sequence is None or sequence < self.packets[0].sequence
            if reset:
                index = bisect_right(self.keyframes, target, key=lambda packet: packet.time) - 1
                if index < 0:
                    return None
                sequence = self.keyframes[index].sequence
            first = max(0, sequence - self.packets[0].sequence)
            packets = list(islice(self.packets, first, first + 512))
            return self.codec, packets, reset


class PictureReader:
    """Decode requested pictures off the GUI thread."""

    def __init__(self, *, width=None):
        self.width = width
        self.lock = threading.RLock()
        self.wake = threading.Event()
        self.cancelled = threading.Event()
        self.thread = None
        self.history = None
        self.target = None
        self.images = {}
        self.requested = 0.0
        self.decode_ms = 0.0
        self.decoded = 0
        self.decoded_cadence = FrameCadence()
        self.timings = StageTimings()
        self.byte_limit = 64 * 1024 * 1024
        self.max_frames = 8
        self.fps = 60.0
        self.lead = .1
        self.active = True
        self.snapshot_until = 0.0
        self.reset_requested = False
        self.codec_creations = 0
        self.reset_reason = 'initial'
        self.decode_phase = 'idle'

    def configure(self, byte_limit, fps, lead=.35, active=True):
        with self.lock:
            previous_active = self.active
            self.active = active or time.monotonic() < self.snapshot_until
            if not self.active:
                self.reset_requested |= previous_active
                if previous_active:
                    self.reset_reason = 'inactive'
                self.target = None
                self.images.clear()
            if (self.byte_limit, self.fps, self.lead, self.max_frames) == (byte_limit, max(1, fps), lead, 24):
                return
            self.byte_limit = byte_limit
            self.max_frames = 24
            self.fps = max(1, fps)
            self.lead = lead
            while len(self.images) > 1 and sum(image.sizeInBytes() for image in self.images.values()) > byte_limit:
                self.images.pop(next(iter(self.images)))

    def get(self, history, frame, exact=False, *, timeline=None):
        acquiring = timeline.begin() if timeline is not None else None
        with self.lock:
            if timeline is not None:
                timeline.end('pip.reader_lock', acquiring)
            # Explicit crop dialogs may request a snapshot of a hidden source.
            self.active = True
            if exact:
                self.snapshot_until = time.monotonic() + .5
            if self.history is not history:
                self.images.clear()
                self.history = history
                self.reset_reason = 'source_changed'
            now = time.monotonic()
            elapsed = max(0, now - self.requested)
            self.requested = now
            cached_backward = frame[0] in self.images and self.target is not None and frame[0] < self.target[0]
            if not cached_backward and (frame != self.target or frame[0] not in self.images):
                # A delayed GUI poll advances with elapsed playback time; it is
                # not a seek and must not restart decoding from a keyframe.
                if self.target is not None and (frame[1] < self.target[1] - .05 or frame[1] > self.target[1] + elapsed + .5):
                    self.reset_requested = True
                    self.reset_reason = 'seek_backward' if frame[1] < self.target[1] else 'seek_forward'
                self.target = frame
                self.wake.set()
            if self.thread is None and not self.cancelled.is_set():
                self.thread = threading.Thread(target=self._run, name="match-sync-picture", daemon=True)
                self.thread.start()
            image = self.images.get(frame[0])
            if image is None and not exact:
                past = [key for key in self.images if frame[0] - .15 <= key <= frame[0]]
                if past:
                    key = max(past)
                    return key, self.images[key]
            return (frame[0], image) if image is not None else None

    def clear_request(self):
        with self.lock:
            self.active = False
            self.history = self.target = None
            self.images.clear()
            self.reset_requested = True
            self.wake.set()

    def _run(self):
        codec = None
        owner = None
        sequence = None
        decoded_until = None
        capacity = 8
        try:
            while not self.cancelled.is_set():
                self.decode_phase = 'idle'
                if not self.wake.wait(1):
                    with self.lock:
                        if self.target is None or not self.active:
                            self.images.clear()
                            codec = owner = sequence = decoded_until = None
                    continue
                self.wake.clear()
                if self.cancelled.is_set():
                    break
                with self.lock:
                    if self.reset_requested:
                        codec = owner = sequence = decoded_until = None
                        self.reset_requested = False
                    if self.target is None or not self.active:
                        codec = owner = sequence = decoded_until = None
                        continue
                    history, (timestamp, target) = self.history, self.target
                if owner is not history:
                    codec = sequence = decoded_until = None
                    with self.lock:
                        self.images.clear()
                horizon = target + min(self.lead, max(1, capacity * 3 // 4) / self.fps)
                if decoded_until is not None and decoded_until >= horizon:
                    continue
                range_started = time.perf_counter()
                result = history.packet_range(sequence, target)
                self.timings.record('display_packet_range', time.perf_counter() - range_started)
                if result is None:
                    continue
                config, packets, reset = result
                if codec is None or reset:
                    if codec is not None and reset:
                        self.reset_reason = 'history_evicted'
                    decoded_until = None
                    codec = av.CodecContext.create(config[0], "r")
                    self.codec_creations += 1
                    codec.extradata = config[1]
                    # UHD streams often have one slice per frame: SLICE then
                    # serializes decoding even when a thread count is configured.
                    width, height = history.video_size
                    uhd = width * height >= 3840 * 2160
                    codec.thread_count = 4 if uhd else 2
                    codec.thread_type = "AUTO" if uhd else "SLICE"
                owner = history
                for packet in packets:
                    if self.cancelled.is_set():
                        break
                    with self.lock:
                        if (not self.active or self.target is None or self.history is not history
                                or self.reset_requested):
                            break
                    started = time.perf_counter()
                    self.decode_phase = 'packet_read'
                    encoded = packet.decode_packet()
                    self.timings.record('display_packet_unpack', time.perf_counter() - started)
                    self.decode_phase = 'decode'
                    decode_started = time.perf_counter()
                    frames = codec.decode(encoded)
                    self.timings.record('display_video_decode', time.perf_counter() - decode_started, items=len(frames))
                    sequence = packet.sequence + 1
                    complete = False
                    for frame in frames:
                        pts = float(frame.pts * frame.time_base)
                        decoded_until = pts
                        with self.lock:
                            requested_target = self.target[1] if self.target is not None else target
                        if pts + .00001 < max(target, requested_target - .05):
                            continue
                        self.decode_phase = 'convert'
                        image = image_from_frame(frame, self.timings, width=self.width)
                        key = history.origin + pts
                        with self.lock:
                            if not self.active or self.history is not history or self.cancelled.is_set():
                                break
                            self.images[key] = image
                            capacity = max(1, min(self.max_frames, self.byte_limit // image.sizeInBytes()))
                            horizon = target + min(self.lead, max(1, capacity * 3 // 4) / self.fps)
                            while len(self.images) > capacity:
                                self.images.pop(next(iter(self.images)))
                            self.decoded += 1
                            self.decoded_cadence.record(time.perf_counter(), key)
                        complete = pts >= horizon
                    self.decode_ms = (time.perf_counter() - started) * 1000
                    if complete:
                        break
        finally:
            self.decode_phase = 'stopped'
            with self.lock:
                self.images.clear()

    def stop(self):
        self.cancelled.set()
        self.wake.set()
        if self.thread is not None:
            self.thread.join(1)
