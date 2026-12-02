"""Present one room's recognition events against the audible media clock."""
from PySide6.QtCore import QObject, QTimer, Signal

from .caption_progress import CaptionProgress
from .delay_captions import DelayedCaptions
from .delayed_media import DelayedMedia


class SynchronizedPlayback(QObject):
    caption = Signal(str, str)
    measured = Signal(object)
    failed = Signal(str)

    def __init__(self, options, begin_playback, tile, source, update_position, parent):
        super().__init__(parent)
        self.media = DelayedMedia(options.playback_delay)
        self.queue = DelayedCaptions()
        self.progress = CaptionProgress()
        self._begin = begin_playback
        self._tile = tile
        self._source = source
        self._update_position = update_position
        self._delay = options.playback_delay
        self._original = options.translation_mode == 'original'
        self._lease = None
        self._last_translated = None
        self._final_pts = None
        self._shown = 0
        self._timer = QTimer(self)
        self._timer.setInterval(35)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def arguments(self, pcm_arguments):
        # Both FFmpeg outputs share the demuxer's normalized origin. Fill any
        # initial audio offset so sample N belongs to media time N / 16000.
        return [*pcm_arguments[:-1], '-af', 'aresample=16000:async=1:first_pts=0',
                pcm_arguments[-1], *self.media.video_arguments]

    def _tick(self):
        if self.media.error:
            self.failed.emit(self.media.error)
            return
        if self._lease is None:
            if not self.media.ready:
                return
            try:
                self._lease = self._begin(self._tile(), self._source, self.media.url)
            except (OSError, ValueError, RuntimeError) as error:
                self.failed.emit(str(error))
                return
            self._lease.update_metrics({'delay_seconds': self._delay})
        if not self._lease.active:
            self.failed.emit('当前格的播放源已变化，请重新开启字幕同步播放')
            return
        position = self._lease.position()
        if position is None:
            return
        self._update_position(position)
        emit = None
        for result in self.queue.poll(position):
            if result['event'] == 'caption_reset':
                self.progress.reset()
                self._last_translated = None
                self._final_pts = None
                value = result.get('text', ''), ''
            else:
                value = self.progress.accept(result, original_only=self._original)
                if result['event'] == 'caption' and value:
                    self._final_pts = result['speech_pts']
            if value:
                emit = value
        if emit is None:
            return
        self.caption.emit(*emit)
        if (emit[1] and self.progress.visible_final != self._last_translated
                and self._final_pts is not None and self._lease is not None):
            self._last_translated = self.progress.visible_final
            self._shown += 1
            metrics = dict(speech_pts=self._final_pts, segment_id=self._last_translated[0],
                           first_zh_error_ms=round((position - self._final_pts) * 1000),
                           shown=self._shown)
            self._lease.update_metrics(metrics)
            self.measured.emit(dict(event='caption_sync', position=position, **metrics))

    def close(self):
        self._timer.stop()
        lease, self._lease = self._lease, None
        if lease is not None:
            lease.close()
        self.media.close()
        self.deleteLater()
