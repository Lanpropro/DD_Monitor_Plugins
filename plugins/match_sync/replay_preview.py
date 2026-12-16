"""Prepared-frame timeline scrubbing and preview size editing."""
import time

from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, QSizeF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from ddm import theme
from .preview_frames import PreviewFrames
from .replay_cache import CACHE_SECONDS, cache_limits
from .diagnostics import PreviewMetrics
from .video import PictureReader


DEFAULT_PREVIEW_RATIO = 280 / 1280


def preview_geometry(width, height, ratio):
    content_width = max(1, min(round(width * ratio), width - 48,
                               round(max(1, height - 72) * 16 / 9)))
    return QRect(8, max(0, height - round(content_width * 9 / 16) - 56),
                 content_width + 24, round(content_width * 9 / 16) + 48)


class PreviewSizePicker(QWidget):
    changed = Signal(float)

    def __init__(self, viewer, parent=None):
        super().__init__(parent)
        self.viewer = viewer
        self.ratio = viewer.replay_preview_ratio
        self.image = QImage(viewer.canvas.image)
        self._drag = None
        self.setMinimumSize(300, 210)
        self.setMouseTracking(True)
        self.setAccessibleName('回看预览大小：拖动右上角调整')
        self.setToolTip('拖动预览窗右上角调整大小；双击恢复默认')
        viewer.picture.video.installEventFilter(self)

    def showEvent(self, event):
        self.image = QImage(self.viewer.canvas.image)
        self.ratio = self.viewer.replay_preview_ratio
        self.update()
        super().showEvent(event)

    def stage_rect(self):
        viewport = self.viewer.picture.video.size()
        area = QRectF(self.rect()).adjusted(8, 8, -8, -32)
        factor = min(area.width() / max(1, viewport.width()), area.height() / max(1, viewport.height()))
        size = QSizeF(viewport.width() * factor, viewport.height() * factor)
        return QRectF(area.center().x() - size.width() / 2, area.center().y() - size.height() / 2, size.width(), size.height())

    def card_rect(self):
        viewport = self.viewer.picture.video.size()
        stage = self.stage_rect()
        scale = stage.width() / max(1, viewport.width())
        rect = QRectF(preview_geometry(viewport.width(), viewport.height(), self.ratio)).adjusted(12, 8, -12, -12)
        return QRectF(stage.x() + rect.x() * scale, stage.y() + rect.y() * scale,
                      rect.width() * scale, rect.height() * scale)

    def handle_rect(self):
        point = self.card_rect().topRight()
        return QRectF(point.x() - 8, point.y() - 8, 16, 16)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Resize:
            self.update()
        return super().eventFilter(watched, event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        stage = self.stage_rect()
        painter.fillRect(stage, QColor('#101216'))
        if not self.image.isNull():
            size = self.image.size().scaled(stage.size().toSize(), Qt.KeepAspectRatio)
            rect = QRectF(0, 0, size.width(), size.height())
            rect.moveCenter(stage.center())
            painter.setRenderHint(QPainter.SmoothPixmapTransform)
            painter.drawImage(rect, self.image)
        else:
            painter.setPen(theme.qcolor(theme.TEXT3))
            painter.drawText(stage, Qt.AlignCenter, '主画面')
        viewport = self.viewer.picture.video.size()
        factor = stage.width() / max(1, viewport.width())
        geometry = preview_geometry(viewport.width(), viewport.height(), self.ratio)
        painter.save()
        painter.setClipRect(stage)
        painter.translate(stage.topLeft())
        painter.scale(factor, factor)
        painter.translate(geometry.topLeft())
        caption = f'02:30 / {self.viewer.replay_minutes:02d}:00'
        paint_preview(painter, QRectF(0, 0, geometry.width(), geometry.height()), self.image, caption, placeholder='回看预览')
        painter.restore()
        corner = self.card_rect().topRight()
        painter.setPen(QPen(theme.qcolor(theme.ACCENT), 2))
        painter.drawLine(corner + QPointF(-8, 0), corner)
        painter.drawLine(corner, corner + QPointF(0, 8))
        painter.setPen(theme.qcolor(theme.TEXT1))
        font = painter.font()
        font.setPixelSize(12)
        painter.setFont(font)
        painter.drawText(QRectF(0, self.height() - 28, self.width(), 24), Qt.AlignCenter,
                         f'预览宽度 {self.ratio:.0%} · 拖动右上角调整')

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.handle_rect().contains(event.position()):
            self._drag = (event.position().x(), self.ratio)
            self.setCursor(Qt.SizeBDiagCursor)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag is not None:
            x, ratio = self._drag
            self.ratio = round(max(.1, min(.6, ratio + (event.position().x() - x) / max(1, self.stage_rect().width()))), 4)
            self.changed.emit(self.ratio)
            self.update()
            event.accept()
        else:
            self.setCursor(Qt.SizeBDiagCursor if self.handle_rect().contains(event.position()) else Qt.ArrowCursor)
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._drag is not None:
            self._drag = None
            self.changed.emit(self.ratio)
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drag = None
            self.ratio = DEFAULT_PREVIEW_RATIO
            self.changed.emit(self.ratio)
            self.update()
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)


def match_color(marker):
    return QColor('#ffeb63' if marker.featured else '#ffb443')


def _player_rows(marker):
    if not marker.players:
        return 0
    if marker.opponents:
        return len(marker.players)  # One header and one row per opponent.
    missing = marker.kills - sum(n for _, n, _ in marker.credits)
    return (len(marker.credits) + 1) // 2 + int(missing > 0)


def _paint_name(painter, area, player):
    slot, width, height, alpha = player
    if not alpha:
        painter.setPen(QColor('#aeb6c4'))
        painter.drawText(area, Qt.AlignCenter, f'左方{slot}号位' if slot <= 5 else f'右方{slot - 5}号位')
        return
    glyph = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
    glyph.fill(QColor('#f5f7fc'))
    glyph.setAlphaChannel(QImage(alpha, width, height, width, QImage.Format_Alpha8))
    scale = min(1., area.width() / width, (area.height() - 3) / height)
    target = QRectF(0, 0, width * scale, height * scale)
    target.moveCenter(area.center())
    painter.drawImage(target, glyph)


def _clutch_heading(marker, side):
    if marker.opponents > 1 or marker.outcome in ('won', 'lost'):
        label = ('独守方', '对手')[side]
        result = ('won', 'lost')[side]
    else:
        # An unresolved duel keeps the original solo player first, even
        # when that player was on the right side of the scoreboard.
        left = marker.players[side][0] <= 5
        label = '左方' if left else '右方'
        result = 'left' if left else 'right'
    if not marker.outcome:
        return label, '#c7a7ff'
    if marker.outcome == result:
        return label + ' · 获胜', '#60e694'
    return label + ' · 失败', '#ff9689'


def _paint_players(painter, area, marker):
    painter.setRenderHint(QPainter.SmoothPixmapTransform)
    painter.fillRect(area, QColor('#1e232d'))
    area.adjust(6, 3, -6, -5)
    rows = _player_rows(marker)
    line = area.height() / rows
    font = painter.font()
    font.setPixelSize(min(13, max(10, int(line - 2))))
    font.setBold(True)
    painter.setFont(font)
    half = area.width() / 2
    if marker.opponents:
        for side, players in enumerate((marker.players[:1], marker.players[1:])):
            heading = QRectF(area.left() + side * half, area.top(), half, line)
            label, color = _clutch_heading(marker, side)
            painter.setPen(QColor(color))
            painter.drawText(heading, Qt.AlignCenter, label)
            for i, player in enumerate(players):
                offset = (1 + i + (rows - 1 - len(players)) / 2) * line
                _paint_name(painter, heading.translated(0, offset).adjusted(8, 0, -8, 0), player)
        painter.setPen(QColor('#939cad'))
        painter.drawText(area, Qt.AlignCenter, 'VS')
        return

    players = {item[0]: item for item in marker.players}
    missing = marker.kills
    credits = sorted(marker.credits, key=lambda item: -item[1])
    for i, (slot, count, _) in enumerate(credits):
        # Anchor each name and action together, even for a very short tag.
        player = players.get(slot, (slot, 0, 0, b''))
        width = min(player[1] or 68, half - 44) + 36
        cell = QRectF(0, area.top() + (i // 2) * line, width, line)
        if i % 2:
            cell.moveLeft(area.center().x() + 9)
        elif i + 1 < len(credits):
            cell.moveRight(area.center().x() - 9)
        else:
            cell.moveLeft(area.center().x() - width / 2)
        _paint_name(painter, cell.adjusted(0, 0, -36, 0), player)
        painter.setPen(QColor('#ff8db6' if count > 1 else '#cbd3df'))
        label = {1: '击杀', 2: '双杀', 3: '三杀', 4: '四杀', 5: '五杀'}.get(count, f'{count} 次')
        painter.drawText(cell, Qt.AlignRight | Qt.AlignVCenter, label)
        missing -= count
    if missing:
        painter.setPen(QColor('#aeb6c4'))
        painter.drawText(area.adjusted(0, area.height() - line, 0, 0), Qt.AlignCenter, f'另有 {missing} 次未确认选手')


class ReplayPreview(QWidget):
    def __init__(self, viewer):
        super().__init__(viewer.picture.video)
        self.viewer = viewer
        self.image = QImage()
        self.caption = ''
        self.marker = None
        self.player_height = 0
        self.request = None
        self.requested_at = 0.
        self.pending = False
        self.displayed_at = None
        self.fallback = None
        self.fallback_active = False
        self.frames = PreviewFrames()
        self.metrics = PreviewMetrics()
        self.metrics.frames = self.frames
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAccessibleName('回看目标画面预览')
        self.timer = QTimer(self)
        self.timer.setInterval(80)
        self.timer.timeout.connect(self.poll)
        self.parentWidget().installEventFilter(self)
        self.hide()

    def reposition(self):
        parent = self.parentWidget()
        geometry = preview_geometry(parent.width(), parent.height(), self.viewer.replay_preview_ratio)
        self.player_height = 0
        if self.marker:
            # Reserve a legible footer even at the minimum preview setting.
            # Keep its bottom edge fixed and fit the video above it.
            rows = _player_rows(self.marker)
            if rows:
                self.player_height = min(24 * rows + 8, max(0, parent.height() - 88))
            width = min(parent.width() - 40, max(268, geometry.width() - 24))
            video = min(round(width * 9 / 16), parent.height() - self.player_height - 64)
            geometry = QRect(8, 0, width + 24, max(1, video) + self.player_height + 48)
            geometry.moveBottom(parent.height() - 9)
        self.setGeometry(geometry)

    def set_retention(self, replay_seconds):
        # Session start sets the limits before any decoder submits frames.
        seconds, _ = cache_limits(replay_seconds)
        self.frames.seconds = seconds
        self.frames.byte_limit = PreviewFrames.DEFAULT_BYTE_LIMIT * seconds // CACHE_SECONDS

    def sync_source(self):
        key = self.viewer.alignment.reference or self.viewer.main.currentData()
        row = self.viewer.rows.get(key) if self.viewer.running else None
        source = row.decoder if row is not None else None
        old = self.frames.source
        if old is source:
            return
        if old is not None:
            old.preview_frames = None
        self.frames.select(source)
        if source is not None:
            source.preview_frames = self.frames

    def show_target(self, stamp, caption, *, marker=None):
        started = time.perf_counter()
        self.sync_source()
        key = self.viewer.alignment.reference or self.viewer.main.currentData()
        row = self.viewer.rows.get(key)
        history = row.decoder.history if row is not None and row.decoder is not None else None
        shifts = self.viewer.replay.shifts_at(stamp)
        if not self.viewer.running or history is None or key not in shifts:
            self.dismiss()
            return
        target = stamp + shifts[key]
        frame = history.frame_at(target)
        if frame is None and getattr(history, 'retained', ()):
            stamp = self.viewer.replay.seek_target(stamp, time.monotonic(), {key: history})
            if stamp is not None:
                target = stamp + self.viewer.replay.shifts_at(stamp)[key]
                frame = history.frame_at(target)
        if frame is None:
            self.dismiss()
            return
        history = history.segment_at(target) or history
        self.metrics.timings.record('preview_lookup', time.perf_counter() - started)
        request = (key, history, frame)
        if request != self.request:
            if (self.request is None or self.request[:2] != request[:2] or self.displayed_at is None
                    or abs(frame[0] - self.displayed_at) > PreviewFrames.MAX_FRAME_ERROR):
                self.image = QImage()
                self.displayed_at = None
            self._cancel_fallback()
            self.metrics.request()
            self.request = request
            self.requested_at = time.monotonic()
            self.pending = True
        self.caption = caption
        self.marker = marker if marker and (marker.players or marker.reason) else None
        self.reposition()
        self.show()
        self.raise_()
        if not self.timer.isActive():
            self.timer.start()
        self.poll()
        self.update()

    def poll(self):
        if self.request is None:
            return
        key, history, frame = self.request
        row = self.viewer.rows.get(key)
        current = self.viewer.alignment.reference or self.viewer.main.currentData()
        if not self.viewer.running or key != current or row is None or row.decoder is None:
            self.dismiss()
            return
        if not self.pending:
            return
        started = time.perf_counter()
        result = self.frames.get(history, frame)
        self.metrics.timings.record('preview_get', time.perf_counter() - started)
        if result is not None:
            self._cancel_fallback()
            self._accept(result, frame, cached=True)
        elif time.monotonic() - self.requested_at >= .12:
            if self.fallback is None:
                self.fallback = PictureReader(width=240)
                self.fallback.configure(1024 * 1024, 8, lead=0.)
            self.fallback_active = True
            result = self.fallback.get(history, frame)
            if result is not None:
                self._accept(result, frame)

    def _cancel_fallback(self):
        if self.fallback_active:
            self.fallback.clear_request()
            self.fallback_active = False

    def _accept(self, result, frame, cached=False):
        if self.pending or self.image.cacheKey() != result[1].cacheKey():
            self.metrics.ready(frame[0] - result[0], cached=cached)
            self.displayed_at = result[0]
            self.image = result[1]
            self.pending = False
            self.update()

    def dismiss(self):
        self.metrics.dismiss()
        self.hide()
        self.timer.stop()
        self.marker = None
        self.player_height = 0
        self.request = None
        self.pending = False
        self.image = QImage()
        self.displayed_at = None
        self._cancel_fallback()

    def stop(self):
        self.dismiss()
        if self.fallback is not None:
            self.fallback.stop()
            self.fallback = None
        if self.frames.source is not None:
            self.frames.source.preview_frames = None
        self.frames.stop()
        self.frames = PreviewFrames()
        self.metrics.frames = self.frames

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Resize:
            self.reposition()
        elif event.type() == QEvent.Hide:
            self.dismiss()
        return super().eventFilter(watched, event)

    def paintEvent(self, event):
        painter = QPainter(self)
        paint_preview(painter, self.rect(), self.image, self.caption,
                      marker=self.marker, player_height=self.player_height)
        if not self.image.isNull():
            self.metrics.paint()


def paint_preview(painter, bounds, image, caption, placeholder='正在读取预览…', *, marker=None, player_height=0):
    painter.setRenderHint(QPainter.Antialiasing)
    rect = QRectF(bounds).adjusted(12, 8, -12, -12)
    painter.setPen(Qt.NoPen)
    for spread in range(8, 0, -1):
        painter.setBrush(QColor(0, 0, 0, 7))
        painter.drawRoundedRect(rect.adjusted(-spread, -spread + 3, spread, spread + 3), 10 + spread, 10 + spread)
    clip = QPainterPath()
    clip.addRoundedRect(rect, 9, 9)
    painter.setClipPath(clip)
    painter.fillRect(rect, QColor('#15181e'))
    picture = rect.adjusted(0, 0, 0, -28 - player_height)
    if not image.isNull():
        size = image.size().scaled(picture.size().toSize(), Qt.KeepAspectRatio)
        destination = QRectF(0, 0, size.width(), size.height())
        destination.moveCenter(picture.center())
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.drawImage(destination, image)
    else:
        painter.setPen(QColor('#c4c8d0'))
        painter.drawText(picture, Qt.AlignCenter, placeholder)
    painter.setPen(match_color(marker) if marker and marker.reason else QColor('#f1f2f5'))
    if marker and painter.fontMetrics().horizontalAdvance(caption) > rect.width() - 12:
        font = painter.font()
        font.setPixelSize(12)
        painter.setFont(font)
    painter.drawText(QRectF(rect.left(), picture.bottom(), rect.width(), 28), Qt.AlignCenter, caption)
    if player_height:
        _paint_players(painter, QRectF(rect.left(), rect.bottom() - player_height, rect.width(), player_height), marker)
