"""Audio waveform lifetime for the currently reviewed material."""
from pathlib import Path

from .hls import input_options
from .media import Job, probe
from .project_media import waveform


class ReviewAudio:
    def __init__(self, hub, service, timeline):
        self.hub, self.service, self.timeline = hub, service, timeline
        self.pending = None
        self.cached = None

    def stop(self):
        if self.pending is not None:
            job, future, _key = self.pending
            job.cancel.set()
            future.cancel()
            self.pending = None

    def reset(self):
        self.stop()
        self.timeline.source_title = ''
        self.timeline.set_waveform([])

    def start(self, entry, *, live=False):
        self.stop()
        self.timeline.source_title = entry['title']
        if live:
            self.timeline.set_waveform([], '录制保存后生成波形')
            return
        if entry.get('has_audio') is False:
            self.timeline.set_waveform([], '素材没有音轨')
            return
        try:
            path = Path(entry['path'])
            key = (path, path.stat().st_mtime_ns, entry['duration'])
            ffmpeg = self.service.options()['ffmpeg']
        except (KeyError, OSError, RuntimeError):
            self.timeline.set_waveform([], '音频波形不可用')
            return
        if self.cached is not None and self.cached[0] == key:
            self.set_peaks(self.cached[1])
            return
        self.timeline.set_waveform([], '正在分析波形…')
        info = dict(entry)
        work = self.hub.root / 'work'
        job = Job('分析预览音频', 'review_waveform')

        def analyze():
            if 'has_audio' not in info:
                inputs = input_options(info['path']) if info.get('index_format') == 'hls' else None
                info['has_audio'] = probe(job, ffmpeg, info['path'], work, input_args=inputs)['has_audio']
            return waveform(job, ffmpeg, info, work)

        self.pending = job, self.hub.pool.submit(analyze), key

    def poll(self):
        if self.pending is None:
            return
        _job, future, key = self.pending
        if not future.done():
            return
        self.pending = None
        try:
            peaks = future.result()
        except Exception:
            self.timeline.set_waveform([], '音频波形不可用')
            return
        self.cached = key, peaks
        self.set_peaks(peaks)

    def set_peaks(self, peaks):
        self.timeline.set_waveform(peaks, '' if peaks else '素材没有音轨')
