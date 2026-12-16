"""Move file-local SRT subtitles only by the visible overlap of the host bar."""
from PySide6.QtCore import QEvent, QObject, QPoint, QRect
from shiboken6 import isValid


class SubtitlePosition(QObject):
    def __init__(self, binding, player):
        super().__init__()
        self.tile = binding.tile
        self.bvid = binding.bvid
        self.player = player
        self.session = player.play_session
        self.position = None
        self.tile.bottom.installEventFilter(self)
        self.tile.video.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Show, QEvent.Hide, QEvent.Move, QEvent.Resize):
            self.sync()
        return False

    def sync(self):
        tile = self.tile
        if (not isValid(tile) or self.player.play_session != self.session
                or (tile.room or {}).get('watchlater_bvid') != self.bvid):
            return
        video, bar = tile.video, tile.bottom
        if not isValid(video) or not isValid(bar) or not video.isVisible():
            return
        position = 100
        # An overlay can be a separate native window. Both rectangles must
        # use the same logical screen coordinates, including during a slide.
        if getattr(bar, 'controls_exposed', bar.isVisible)():
            area = QRect(video.mapToGlobal(QPoint()), video.size())
            controls = QRect(bar.mapToGlobal(QPoint()), bar.size())
            overlap = area.intersected(controls).height()
            if overlap:
                position -= round(100 * overlap / max(1, area.height()))
        if position != self.position:
            try:
                self.player._set('file-local-options/sub-pos', position)
            except (RuntimeError, ValueError):
                return
            self.position = position
