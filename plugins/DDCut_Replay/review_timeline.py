"""Three fixed tracks for inspecting a single recording."""
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPolygonF

from ddm import theme

from .home_review import HomeTimeline
from .timeline import timecode


WHEEL_MODIFIERS = {'Alt': Qt.AltModifier, 'Shift': Qt.ShiftModifier, 'Ctrl': Qt.ControlModifier}
WHEEL_DEFAULTS = {'zoom': 'Alt', 'pan': 'Shift'}


def timeline_wheel_modifier(preferences, action):
    saved = preferences.get('review_timeline_wheel', {})
    modifier = saved.get(action) if isinstance(saved, dict) else None
    if isinstance(modifier, str) and (not modifier or modifier in WHEEL_MODIFIERS):
        return modifier
    return WHEEL_DEFAULTS[action]


def audio_waveform_path(peaks, lane, first, last, to_x):
    baseline = lane.bottom() - 1
    path = QPainterPath()
    if first >= last:
        return path
    # Combine samples narrower than a pixel so dense timelines preserve peaks.
    step = max(1, int(1 / max(.000001, to_x(first + 1) - to_x(first))))
    path.moveTo(to_x(first), baseline)
    for index in range(first, last, step):
        stop = min(last, index + step)
        height = max(.75, max(peaks[index:stop]) * (lane.height() - 4))
        path.lineTo(to_x(index), baseline - height)
        path.lineTo(to_x(stop), baseline - height)
    path.lineTo(to_x(last), baseline)
    path.closeSubpath()
    return path


class ReviewTimeline(HomeTimeline):
    MIN_ZOOM = .5
    endpointDragFinished = Signal()

    def __init__(self, preferences=None):
        super().__init__()
        self.preferences = preferences if preferences is not None else {}
        self.setMinimumHeight(145)
        self.setMaximumHeight(16777215)
        self.setAccessibleName('素材时间轴，弹幕热度、视频、音频')
        self.setToolTip('拖动定位。点击标记选中，双击定位，Ctrl＋点击可多选。')
        self.endpoint_dragged = False
        self.source_title = ''
        self.audio_message = ''
        self.waveform = []
        self.waveform_key = None
        self.waveform_path = QPainterPath()

    def set_waveform(self, peaks, message=''):
        self.waveform, self.audio_message = peaks, message
        self.waveform_key = None
        self.update()

    def wheel_modifier(self, action):
        return timeline_wheel_modifier(self.preferences, action)

    def set_wheel_modifier(self, action, modifier):
        other = 'pan' if action == 'zoom' else 'zoom'
        bindings = {key: self.wheel_modifier(key) for key in WHEEL_DEFAULTS}
        if modifier and bindings[other] == modifier:
            bindings[other] = bindings[action]
        bindings[action] = modifier
        self.preferences['review_timeline_wheel'] = bindings
        return bindings

    def wheelEvent(self, event):
        pixel = event.pixelDelta()
        delta = pixel.y() or pixel.x()
        if delta:
            steps = delta / 60
        else:
            angle = event.angleDelta()
            steps = (angle.y() or angle.x()) / 120
        modifiers = event.modifiers()
        if steps and self.duration and modifiers == WHEEL_MODIFIERS.get(self.wheel_modifier('zoom')):
            self.set_zoom(self.zoom * 1.25 ** steps, anchor=self.seconds_at(event.position().x()))
        elif steps and self.duration and modifiers == WHEEL_MODIFIERS.get(self.wheel_modifier('pan')):
            self.set_view_start(round((self.view_start - self.span * .12 * steps) * 1000))
            self.viewChanged.emit()
        else:
            event.ignore()
            return
        event.accept()

    def lane(self, index):
        height = max(22, (self.height() - 30) / 3)
        return QRectF(83, 27 + index * height, max(1, self.width() - 95), height - 4)

    def track(self):
        return self.lane(1)

    def heat_track(self):
        return self.lane(0)

    def audio_track(self):
        return self.lane(2)

    def range_track(self):
        return self.track().adjusted(0, 21, 0, 0)

    def marker_y(self):
        return round(self.track().top() + 9)

    def mousePressEvent(self, event):
        point = event.position()
        if not self.track().left() <= point.x() <= self.track().right():
            event.ignore()
            return
        if self.zoom < 1 and point.x() > self.x_for(self.duration) + 1:
            event.ignore()
            return
        marker = self.marker_at(point)
        if event.button() == Qt.LeftButton and marker is not None:
            self.setFocus(Qt.MouseFocusReason)
            self.select_annotation(marker=marker, additive=bool(event.modifiers() & Qt.ControlModifier))
            event.accept()
            return
        if (event.button() == Qt.LeftButton and not event.modifiers() & Qt.ControlModifier
                and self.range_track().contains(point) and self.endpoint_at(point) is None):
            stamp = self.seconds_at(point.x())
            for index in reversed(range(len(self.ranges))):
                item = self.ranges[index]
                if item['start'] <= stamp <= item['end']:
                    self.rangeRequested.emit(index)
                    self.select_annotation()
                    event.accept()
                    return
        if event.button() == Qt.LeftButton and self.duration and (
                self.audio_track().contains(point) or point.y() < self.heat_track().top()):
            self.setFocus(Qt.MouseFocusReason)
            self.dragging = 'seek'
            self.seekRequested.emit(self.seconds_at(point.x()))
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.dragging in ('start', 'end'):
            self.endpoint_dragged = True
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if self.endpoint_dragged:
            self.endpoint_dragged = False
            self.endpointDragFinished.emit()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        accent = theme.qcolor(theme.ACCENT)
        text = theme.qcolor(theme.TEXT1)
        muted = theme.qcolor(theme.TEXT3)
        track = self.track()
        for index, label in enumerate(('弹幕热度', '视频', '音频')):
            lane = self.lane(index)
            painter.setPen(muted)
            painter.drawText(QRectF(8, lane.y(), 68, lane.height()), Qt.AlignVCenter, label)
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.qcolor(theme.BG))
            painter.drawRoundedRect(lane, 3, 3)
        painter.setPen(muted)
        precise = self.span < 25
        label_width = painter.fontMetrics().horizontalAdvance(
            timecode(self.view_start + self.span, milliseconds=precise)) + 10
        ticks = max(2, min(7, int(track.width() / (label_width + 18))))
        for i in range(ticks):
            value = self.view_start + self.span * i / (ticks - 1)
            align = Qt.AlignLeft if i == 0 else Qt.AlignRight if i == ticks - 1 else Qt.AlignHCenter
            x = min(track.right() - label_width, max(track.left(), self.x_for(value) - label_width / 2))
            painter.drawText(QRectF(x, 0, label_width, 24), align | Qt.AlignVCenter,
                             timecode(value, milliseconds=precise))
        for i in range((ticks - 1) * 5 + 1):
            x = track.left() + track.width() * i / ((ticks - 1) * 5)
            painter.drawLine(QPointF(x, 26), QPointF(x, 20 if i % 5 == 0 else 23))

        heat = self.heat_track()
        painter.save()
        media_right = min(track.right(), self.x_for(self.duration))
        painter.setClipRect(heat.adjusted(0, 0, media_right - heat.right(), 0))
        peak = max((point['count'] for point in self.heat_points), default=0)
        if peak:
            for point in self.heat_points:
                x = self.x_for(point['time'] - 2.5)
                width = self.x_for(point['time'] + 2.5) - x
                if x > heat.right() or x + width < heat.left():
                    continue
                height = heat.height() * point['count'] / peak
                color = QColor(accent)
                color.setAlpha(185 if point['level'] == 'core' else 90)
                painter.fillRect(QRectF(x, heat.bottom()-height, max(1, width-1), height), color)
        painter.restore()

        if self.duration:
            fill = theme.qcolor(theme.ACCENT_SOFT)
            video = track.adjusted(0, 0, media_right - track.right(), 0)
            audio = self.audio_track()
            audio.setRight(media_right)
            painter.fillRect(video, fill)
            painter.fillRect(audio, theme.qcolor(theme.CONTENT_HOVER))
            painter.setPen(accent)
            painter.drawLine(video.topLeft(), video.topRight())
            self.draw_audio(painter, audio, accent, muted)

        lane = self.range_track()
        painter.save()
        painter.setClipRect(lane)
        for index, item in enumerate(self.ranges):
            if index != self.selected_range:
                self.draw_range(painter, item['start'], item['end'], f'选区 {index+1}',
                                theme.qcolor(theme.ACCENT_SOFT if item['enabled'] else theme.CONTENT_HOVER))
        start, end = self.endpoints
        if start is not None and end is not None and start < end:
            self.draw_range(painter, start, end, f'选区 {self.selected_range+1}' if self.selected_range >= 0 else '待保存选区',
                            theme.qcolor(theme.ACCENT_SOFT))
        if self.source_title:
            ranges = [(item['start'], item['end']) for item in self.ranges]
            if start is not None and end is not None and start < end:
                ranges.append((start, end))
            ranges.extend((stamp, stamp) for stamp in self.endpoints if stamp is not None)
            first = min((left for left, right in ranges if right >= self.view_start),
                        default=min(self.duration, self.view_start + self.span))
            caption = lane.adjusted(7, 0, min(0, self.x_for(first) - lane.right()) - 8, 0)
            if caption.width() >= 36:
                painter.setPen(text)
                painter.drawText(caption, Qt.AlignVCenter,
                                 painter.fontMetrics().elidedText(self.source_title, Qt.ElideRight, round(caption.width())))
        painter.restore()
        for index, stamp in enumerate(self.endpoints):
            if stamp is None or not lane.left() <= self.x_for(stamp) <= lane.right():
                continue
            x, y = self.x_for(stamp), lane.top()
            color = text if index in self.selected_endpoints else accent
            painter.fillRect(QRectF(x-1, y, 2, lane.height()), color)
            painter.setPen(Qt.NoPen)
            painter.setBrush(color)
            painter.drawPolygon(QPolygonF([QPointF(x, y), QPointF(x+(8 if index == 0 else -8), y+5),
                                            QPointF(x, y+10)]))

        last_label = -100
        for index, marker in enumerate(self.markers):
            x, marker_y = self.x_for(marker['time']), self.marker_y()
            if not track.left() <= x <= track.right():
                continue
            selected = index in self.selected_markers
            painter.setBrush(accent)
            painter.setPen(QPen(text, 1.5) if selected else Qt.NoPen)
            painter.drawPolygon(QPolygonF([QPointF(x, marker_y-4), QPointF(x+4, marker_y),
                                            QPointF(x, marker_y+4), QPointF(x-4, marker_y)]))
            if x - last_label >= 75:
                painter.setPen(text if selected else muted)
                label = QRectF(max(track.left(), min(x+7, track.right()-70)), marker_y-8, 70, 16)
                painter.drawText(label, Qt.AlignVCenter, painter.fontMetrics().elidedText(marker['title'], Qt.ElideRight, 68))
                last_label = x

        position = self.x_for(self.position)
        if track.left() <= position <= track.right():
            painter.fillRect(QRectF(position - .5, 24, 1, self.audio_track().bottom() - 24), text)
            painter.setBrush(text)
            painter.setPen(Qt.NoPen)
            painter.drawPolygon(QPolygonF([QPointF(position-5, 24), QPointF(position+5, 24), QPointF(position, 30)]))

    def draw_audio(self, painter, lane, accent, muted):
        if not self.waveform:
            painter.setPen(muted)
            painter.drawText(lane.adjusted(7, 0, -7, 0), Qt.AlignVCenter, self.audio_message)
            return
        key = (lane, self.duration, self.view_start, self.span)
        if self.waveform_key != key:
            rate = len(self.waveform) / self.duration
            first = max(0, int(self.view_start * rate))
            last = min(len(self.waveform), int((self.view_start + self.span) * rate) + 2)
            self.waveform_path = audio_waveform_path(self.waveform, lane, first, last,
                                                    lambda index: self.x_for(index / rate))
            self.waveform_key = key
        painter.save()
        painter.setClipRect(lane)
        painter.fillPath(self.waveform_path, accent)
        painter.restore()

    def draw_range(self, painter, start, end, title, color):
        track = self.range_track()
        left = max(track.left(), self.x_for(start))
        right = min(track.right(), self.x_for(end))
        if right > left:
            rect = QRectF(left, track.top(), right-left, track.height())
            painter.fillRect(rect, color)
            if rect.width() >= 55:
                painter.setPen(theme.qcolor(theme.TEXT2))
                painter.drawText(rect.adjusted(8, 0, -5, 0), Qt.AlignVCenter,
                                 painter.fontMetrics().elidedText(title, Qt.ElideRight, round(rect.width()-13)))
