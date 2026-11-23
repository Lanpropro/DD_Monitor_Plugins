"""Full review timeline with markers on the seek track."""
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF

from ddm import theme

from .home_review import HomeTimeline
from .timeline import timecode


class ReviewTimeline(HomeTimeline):
    endpointDragFinished = Signal()

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(145)
        self.setMaximumHeight(16777215)
        self.setAccessibleName('素材时间轴，含标记的播放进度、弹幕热度和选区')
        self.setToolTip('拖动播放进度定位。点击标记选中，双击定位，Ctrl＋点击可多选。')
        self.endpoint_dragged = False

    def lane(self, index):
        height = max(22, (self.height() - 30) / 3)
        return QRectF(83, 27 + index * height, max(1, self.width() - 95), height - 4)

    def track(self):
        return self.lane(0)

    def heat_track(self):
        return self.lane(1)

    def range_track(self):
        return self.lane(2)

    def marker_y(self):
        return round(self.track().top() + 23)

    def mousePressEvent(self, event):
        point = event.position()
        if not self.track().left() <= point.x() <= self.track().right():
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
        for index, label in enumerate(('播放进度', '弹幕热度', '选区')):
            lane = self.lane(index)
            painter.setPen(muted)
            painter.drawText(QRectF(8, lane.y(), 68, lane.height()), Qt.AlignVCenter, label)
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.qcolor(theme.BG))
            painter.drawRoundedRect(lane, 3, 3)
        painter.setPen(muted)
        precise = self.span < 25 and self.zoom > 1
        label_width = painter.fontMetrics().horizontalAdvance(timecode(self.duration, milliseconds=precise)) + 10
        ticks = max(2, min(7, int(track.width() / (label_width + 18))))
        for i in range(ticks):
            value = self.view_start + self.span * i / (ticks - 1)
            align = Qt.AlignLeft if i == 0 else Qt.AlignRight if i == ticks - 1 else Qt.AlignHCenter
            x = min(track.right() - label_width, max(track.left(), self.x_for(value) - label_width / 2))
            painter.drawText(QRectF(x, 0, label_width, 24), align | Qt.AlignVCenter,
                             timecode(value, milliseconds=precise))
        y = track.top() + 9
        position = self.x_for(self.position)
        painter.fillRect(QRectF(track.left(), y-3, track.width(), 6), theme.qcolor(theme.CONTENT_HOVER))
        width = max(0, min(track.width(), position - track.left()))
        painter.fillRect(QRectF(track.left(), y-3, width, 6), accent)
        if track.left() <= position <= track.right():
            painter.fillRect(QRectF(position - 1, track.top(), 2, track.height()), text)
            painter.setBrush(text)
            painter.setPen(Qt.NoPen)
            painter.drawPolygon(QPolygonF([QPointF(position - 5, track.top()), QPointF(position + 5, track.top()),
                                           QPointF(position, track.top() + 6)]))

        heat = self.heat_track()
        painter.save()
        painter.setClipRect(heat)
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
            painter.fillRect(QRectF(x - .5, y + 3, 1, marker_y - y - 3), text if selected else accent)
            painter.setBrush(accent)
            painter.setPen(QPen(text, 1.5) if selected else Qt.NoPen)
            painter.drawPolygon(QPolygonF([QPointF(x, marker_y-4), QPointF(x+4, marker_y),
                                            QPointF(x, marker_y+4), QPointF(x-4, marker_y)]))
            if x - last_label >= 75:
                painter.setPen(text if selected else muted)
                label = QRectF(max(track.left(), min(x+7, track.right()-70)), marker_y-8, 70, 16)
                painter.drawText(label, Qt.AlignVCenter, painter.fontMetrics().elidedText(marker['title'], Qt.ElideRight, 68))
                last_label = x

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
