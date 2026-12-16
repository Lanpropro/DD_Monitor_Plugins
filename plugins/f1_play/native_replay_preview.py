"""Keep small PTS-labelled screenshots for the stock replay slider."""
from bisect import bisect_left
from math import isfinite
from time import monotonic

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage


class NativeReplayPreview:
    byte_limit = 8 * 1024 * 1024
    max_error = .65

    def __init__(self, replay):
        self.replay = replay
        self.stock = replay.match.replay_bar.preview
        self.stock_show = self.stock.show_target
        self.stock_dismiss = self.stock.dismiss
        self.stock.show_target = self.show_target
        self.stock.dismiss = self.dismiss
        self.overlay = None
        self.frames = []
        self.reset()

    def reset(self):
        self.frames.clear()
        self.byte_size = 0
        self.last_position = self.target = self.displayed_interval = None
        self.next_sample = 0.
        if self.overlay is not None:
            self.overlay.dismiss()

    def close(self):
        self.reset()
        del self.stock.show_target
        del self.stock.dismiss
        if self.overlay is not None:
            self.overlay.deleteLater()
            self.overlay = None

    def live(self, source, now):
        replay, native = self.replay, self.replay.native
        return (replay.match.replay is replay and source == (native.row, native.player, native.epoch)
                and not replay.following_player and native.advancing(now)
                and replay.match.isVisible() and not replay.match.window().isMinimized())

    def wants_frame(self, source, now):
        if now < self.next_sample or not self.live(source, now):
            return False
        position = self.replay.native.position
        if position is None or position == self.last_position:
            return False
        self.last_position = position
        self.next_sample = now + 1.
        return True

    def push_frame(self, source, low, high, origin, image):
        now = monotonic()
        native = self.replay.native
        if (not self.live(source, now) or not all(isinstance(v, (int, float)) and isfinite(v)
                for v in (low, high, origin, native.origin)) or abs(native.origin - origin) > .02
                or not 0 <= high - low <= .12):
            return
        # screenshot-raw has no PTS. Its video frame was obtained between the
        # two observations of the same player/epoch. Keep that uncertainty.
        media = (low + high) / 2
        index = bisect_left(self.frames, media, key=lambda item: item[0])
        if any(abs(self.frames[i][0] - media) < .25
               for i in range(max(0, index - 1), min(len(self.frames), index + 1))):
            return
        small = image.scaled(min(240, image.width()), min(135, image.height()),
                             Qt.KeepAspectRatio, Qt.FastTransformation).convertToFormat(QImage.Format_RGB888)
        if small.isNull():
            return
        self.frames.insert(index, (media, small, low, high))
        self.byte_size += small.sizeInBytes()
        while self.byte_size > self.byte_limit or self.frames[-1][0] - self.frames[0][0] > self.replay.seconds:
            self.byte_size -= self.frames.pop(0)[1].sizeInBytes()

    def dismiss(self):
        self.target = self.displayed_interval = None
        if self.overlay is not None:
            self.overlay.dismiss()
        self.stock_dismiss()

    def show_target(self, stamp, caption):
        replay = self.replay
        if replay.match.replay is not replay:
            return self.stock_show(stamp, caption)
        if not self.frames:
            return self.dismiss()
        shifts, cache = replay.shifts_at(stamp), replay.read_cache(monotonic())
        segment = replay.segment(stamp, shifts, cache, replay.peer_histories())
        if segment is None:
            return self.dismiss()
        media = stamp + shifts[replay.key] - replay.native.origin
        span = cache[segment[0]]
        index = bisect_left(self.frames, media, key=lambda item: item[0])
        nearby = self.frames[max(0, index - 1):index + 1]
        nearest = min((item for item in nearby if span[0] <= item[2] <= item[3] <= span[1]),
                      key=lambda item: abs(item[0] - media), default=None)
        if nearest is None or max(abs(nearest[2] - media), abs(nearest[3] - media)) > self.max_error:
            return self.dismiss()
        if self.overlay is None:
            # Use the store's existing painting, size setting and geometry. A
            # native child can be raised over mpv's own Windows output window.
            self.overlay = type(self.stock)(replay.match)
            self.overlay.setAttribute(Qt.WA_DontCreateNativeAncestors)
            self.overlay.setAttribute(Qt.WA_NativeWindow)
        self.target = media
        self.displayed_interval = nearest[2:]
        overlay = self.overlay
        overlay.displayed_at, overlay.image = nearest[:2]
        overlay.caption = caption
        overlay.reposition()
        overlay.show()
        overlay.raise_()
        overlay.update()

    def state(self):
        visible = self.overlay is not None and self.overlay.isVisible()
        return dict(count=len(self.frames), bytes=self.byte_size, byte_limit=self.byte_limit,
                    bounds=[self.frames[0][0], self.frames[-1][0]] if self.frames else None,
                    visible=visible, target_media=self.target if visible else None,
                    displayed_interval=self.displayed_interval if visible else None,
                    displayed_media=self.overlay.displayed_at if visible else None)
