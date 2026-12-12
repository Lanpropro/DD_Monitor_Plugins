"""Map original recording cues into edited clips and sample visible filmstrip frames."""
from collections import OrderedDict
from math import ceil, floor, isfinite
from pathlib import Path
import tempfile

from PySide6.QtCore import QRectF, QTimer
from PySide6.QtGui import QImage

from .highlights import HighlightReader, STEP
from .hls import input_options
from .media import Job, check_cancel, run_process

MAX_FRAMES = 384  # ~8 MiB at 96x54 RGB32.


def source_span(item, start, end):
    origin, speed = item.get('in', item.get('start', 0)), item.get('speed', 1)
    return origin, origin + (end - start) * speed, speed


def project_annotations(project, videos, heat):
    """Split points belong to the right-hand piece. A separate audio clip adds no duplicate."""
    markers, bars = {}, []
    for item, start, end in videos:
        path = item['source']
        info = project['media'][path]
        origin, stop, speed = source_span(item, start, end)
        for marker in info.get('markers', ()):
            stamp = marker.get('time') if isinstance(marker, dict) else None
            if not isinstance(stamp, (int, float)) or not isfinite(stamp):
                continue
            if origin - 1e-8 <= stamp < stop - 1e-8:
                at = start + max(0, stamp - origin) / speed
                markers.setdefault(round(at, 6), (at, stamp, str(marker.get('title') or '标记')))
        for stamp, count in heat.get(path, ()):
            a, b = max(origin, stamp - STEP / 2), min(stop, stamp + STEP / 2)
            if a < b and count:
                bars.append((start + (a - origin) / speed, start + (b - origin) / speed, count))
    return sorted(markers.values()), bars


def read_heat(job, info):
    check_cancel(job)
    keywords = info.get('heat_keywords', '').replace('，', ',').split(',')
    result = HighlightReader().analyze(info['danmaku_path'], info.get('segments', []),
        info['duration'], info.get('heat_threshold', 80), [k.strip() for k in keywords if k.strip()],
        info.get('danmaku_offset', 0))
    check_cancel(job)
    return [(point['time'], point['count']) for point in result['points'] if point['count']]


def read_frame(job, ffmpeg, work, path, stamp):
    """Bound seek work to one frame. Keep no files after the task finishes."""
    if not Path(path).is_file():
        return b''
    inputs = input_options(path) if Path(path).suffix.lower() == '.m3u8' else ['-i', path]
    Path(work).mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='timeline-', dir=work) as folder:
        target = Path(folder) / 'frame.bmp'
        run_process(job, [ffmpeg, '-v', 'error', '-threads', '1', '-ss', str(stamp),
                          '-protocol_whitelist', 'file,crypto,data', *inputs, '-an', '-sn',
                          '-frames:v', '1', '-vf', 'scale=96:54:force_original_aspect_ratio=decrease,pad=96:54:(ow-iw)/2:(oh-ih)/2',
                          '-threads', '1', str(target)], folder, capture=True)
        return target.read_bytes() if target.exists() else b''


class TimelineMedia:
    """One background request at a time, shared with the plugin's existing worker pool."""
    def __init__(self, timeline, pool, ffmpeg, work):
        self.timeline, self.pool, self.ffmpeg, self.work = timeline, pool, ffmpeg, work
        self.frames = OrderedDict()
        self.heat = {}
        self.job = None
        self.remaining = 0
        self.timer = QTimer(timeline)
        self.timer.setInterval(75)
        self.timer.timeout.connect(self.collect)

    def stop(self):
        self.timer.stop()
        if self.job:
            self.job.cancel.set()
            self.job.future.cancel()
            self.job = None

    def dispose(self):
        self.stop()
        self.timer.timeout.disconnect(self.collect)
        self.timer.deleteLater()

    def request(self, kind, key, callback, *args):
        if self.pool is None or not self.timeline.isVisible():
            return
        job = Job('工程时间轴', kind)
        try:
            job.future = self.pool.submit(callback, job, *args)
        except RuntimeError:  # The plugin has already shut down the pool.
            self.pool = None
            return
        self.job, self.key = job, key
        self.timer.start()

    def collect(self):
        if not self.job or not self.job.future.done():
            return
        self.timer.stop()
        job, self.job = self.job, None
        result = None if job.future.cancelled() or job.future.exception() else job.future.result()
        if job.kind == 'heat':
            self.heat[self.key] = result or []
            self.timeline.refresh_annotations()
        else:
            self.frames[self.key] = QImage.fromData(result) if result else QImage()
            if len(self.frames) > MAX_FRAMES:
                self.frames.popitem(last=False)
        self.timeline.update()

    def begin_paint(self):
        # A viewport larger than the cache must not continually evict and resample itself.
        self.remaining = MAX_FRAMES
        if not self.job and self.timeline.show_heat and self.timeline.has_heat:
            media = self.timeline.project['media']
            for item, _, _ in self.timeline.videos:
                path = item['source']
                if path not in self.heat and media[path].get('danmaku_path'):
                    self.request('heat', path, read_heat, dict(media[path]))
                    break

    def paint_frames(self, painter, item, rect, canvas, scale):
        if not self.ffmpeg or not self.remaining or rect.width() < 18:
            return
        strip = rect.adjusted(2, 20, -2, -2)
        visible = strip.intersected(canvas)
        if visible.isEmpty():
            return
        width = round(strip.height()*16/9)
        first = floor((visible.left() - strip.left()) / width)
        last = min(first+self.remaining, ceil((visible.right() - strip.left()) / width))
        self.remaining -= last - first
        painter.save()
        painter.setClipRect(visible)
        for index in range(first, last):
            offset = index * width
            stamp = item['in'] + offset * item['speed'] / scale
            key = item['source'], round(stamp, 3)
            if key in self.frames:
                self.frames.move_to_end(key)
                image = self.frames[key]
                if not image.isNull():
                    painter.drawImage(QRectF(strip.left()+offset, strip.top(), width, strip.height()), image)
            elif not self.job:
                self.request('frame', key, read_frame, self.ffmpeg, self.work, *key)
        painter.restore()
