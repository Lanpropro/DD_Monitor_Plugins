"""Group replay uses historical presentation positions, leaving live alignment running."""
from bisect import bisect_right
from collections import deque
import time

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFontDatabase, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QSizePolicy, QSlider, QStyle, QToolTip, QVBoxLayout, QWidget
from ddm import theme

from .engine import RATE
from .highlights import HighlightDetector
from .panels import ConsoleIconButton
from .replay_cache import REPLAY_SECONDS
from .replay_preview import ReplayPreview, match_color


RECONNECT_GAP_SECONDS = 5.0


class ReplayTimeline:
    def __init__(self, seconds=REPLAY_SECONDS):
        self.seconds = seconds
        self.states = deque()
        self.messages = deque()
        self.highlights = HighlightDetector()
        self.delay = 0.0
        self.cursor = None

    @property
    def active(self):
        return self.delay > 0

    def observe(self, now, live_clock, shifts):
        if not self.states or now - self.states[-1][0] >= .2:
            self.states.append((now, {key: live_clock + shift - now for key, shift in shifts.items()}))
        while len(self.states) > 1 and self.states[1][0] < now - self.seconds:
            self.states.popleft()
        while self.messages and self.messages[0][0] < now - self.seconds:
            self.messages.popleft()

    def shifts_at(self, stamp):
        index = bisect_right(self.states, stamp, key=lambda state: state[0]) - 1
        if not self.states:
            return {}
        index = max(0, index)
        before, shifts = self.states[index]
        if index + 1 >= len(self.states):
            return shifts
        after, following = self.states[index + 1]
        fraction = max(0, min(1, (stamp - before) / (after - before)))
        return {key: value + (following[key] - value) * fraction
                if key in following and abs(following[key] - value) < .1 else value
                for key, value in shifts.items()}

    @staticmethod
    def valid(stamp, shifts, histories, bounds_cache=None):
        return ReplayTimeline._playable_segments(stamp, shifts, histories, bounds_cache) is not None

    @staticmethod
    def _playable_segments(stamp, shifts, histories, bounds_cache=None):
        if not histories or any(key not in shifts for key in histories):
            return None
        segments = []
        for key, history in histories.items():
            target = stamp + shifts[key]
            cached = bounds_cache.get(key) if bounds_cache is not None else None
            if cached is not None and cached[1][0] <= target <= cached[1][1]:
                segment, bounds = cached
            else:
                lookup = getattr(history, 'replay_bounds_at', None)
                segment, bounds = lookup(target) if lookup is not None else (history, history.bounds_at(target))
                if segment is None or bounds is None:
                    return None
                if bounds_cache is not None:
                    bounds_cache[key] = (segment, bounds)
            origin = segment.origin
            audio = segment.audio
            if (origin is None or not bounds[0] <= target <= bounds[1]
                    or not origin + max(0, audio.end - audio.capacity) / RATE <= target < origin + audio.end / RATE):
                return None
            segments.append(segment)
        return tuple(segments)

    def _ranges(self, now, histories):
        ranges = []
        lower = upper = None
        newer = None
        missed = False
        reconnect = any(getattr(history, 'retained', ()) for history in histories.values())
        # Reuse continuous video intervals within this scan only. A new scan
        # must observe eviction/reconnection; seek still validates independently.
        bounds_cache = {}
        for stamp, shifts in reversed(self.states):
            if stamp < now - self.seconds:
                break
            segments = self._playable_segments(stamp, shifts, histories, bounds_cache)
            if segments is None:
                if lower is not None:
                    if not reconnect or lower - stamp > RECONNECT_GAP_SECONDS:
                        break
                    missed = True
                continue
            if lower is None:
                upper = stamp
            elif segments != newer:
                if lower - stamp > RECONNECT_GAP_SECONDS:
                    break
                ranges.append((lower, upper))
                upper = stamp
            elif missed:
                break  # A gap within a single connection is not a reconnect.
            lower = stamp
            newer = segments
            missed = False
        if lower is not None:
            ranges.append((lower, upper))
        return ranges

    def available(self, now, histories):
        ranges = self._ranges(now, histories)
        return (ranges[-1][0], ranges[0][1]) if ranges else None

    def seek_target(self, stamp, now, histories):
        ranges = self._ranges(now, histories)
        if not ranges:
            return None
        stamp = min(max(stamp, ranges[-1][0]), ranges[0][1])
        if self.valid(stamp, self.shifts_at(stamp), histories):
            return stamp
        return next((start for start, _end in reversed(ranges) if start > stamp), None)

    def seek(self, stamp, now, histories):
        stamp = self.seek_target(stamp, now, histories)
        if stamp is None:
            return False
        self.delay = max(.001, now - stamp)
        self.cursor = stamp
        return True

    def advance_gap(self, stamp, now, histories):
        ranges = self._ranges(now, histories)
        for (start, _), (_, older_end) in zip(ranges, ranges[1:]):
            if older_end <= stamp < start:
                self.delay = max(.001, now - start)
                self.cursor = start
                return start
        return None

    def live(self):
        self.delay = 0.0
        self.cursor = None

    def presentation(self, live_clock, shifts, now=None):
        now = time.monotonic() if now is None else now
        if not self.active:
            return live_clock, shifts
        stamp = now - self.delay
        return stamp, self.shifts_at(stamp)

    def record_message(self, stamp, event):
        self.messages.append((stamp, dict(event)))

    def messages_between(self, start, end):
        first = bisect_right(self.messages, start, key=lambda message: message[0])
        last = bisect_right(self.messages, end, key=lambda message: message[0])
        return [dict(self.messages[index][1]) for index in range(first, last)]


def _kill_description(marker):
    names = {2: '双杀', 3: '三杀', 4: '四杀', 5: '五杀'}

    def count(n):
        return f'{n} 次（{names[n]}）' if n in names else f'{n} 次'

    title = f'击杀 · {marker.kills} 次'
    best = max((n for _, n, _ in marker.credits), default=0)
    if marker.kill_teams == 3:
        title = f'双方交火 · {marker.kills} 次'
        if best in names:
            title = f'双方交火 · 含{names[best]}'
    elif len(marker.credits) > 1:
        title = f'多人击杀 · {marker.kills} 次'
        if marker.kills == 4 and [n for _, n, _ in marker.credits] == [2, 2]:
            title = '同队两人各双杀'
        elif best in names:
            title = f'多人击杀 · 含{names[best]}'
    elif best == marker.kills and best in names:
        title = f'同一人{names[best]}'

    lines = [title]
    if best in names and best != marker.kills:
        lines.append(f'本组合计 {marker.kills} 次击杀')
    uncredited = marker.kills
    for slot, group, total in marker.credits:
        player = f'左方 {slot} 号位' if slot <= 5 else f'右方 {slot - 5} 号位'
        lines.append(f'{player} · 本组 {count(group)} · 本回合累计 {total} 次')
        uncredited -= group
    if marker.credits and uncredited:
        lines.append(f'本组另有 {uncredited} 次未确认选手')
    return title, '\n'.join(lines)


class TimelineSlider(QSlider):
    dragging = False
    pressed_marker = None
    markers = ()

    def marker_points(self):
        points = []
        clutch = None
        for value, marker in self.markers:
            x = QStyle.sliderPositionFromValue(self.minimum(), self.maximum(), value, max(1, self.width() - 1))
            x = max(4, min(self.width() - 5, x))
            if marker.kind == 'clutch':
                # Separate a 1vN and its duel in the same lane, keeping both
                # hit targets on screen even at the live edge.
                if marker.opponents == 1 and clutch is not None:
                    start, previous = points[clutch]
                    if x - start < 9 and self.width() >= 18:
                        x = min(self.width() - 5, start + 9)
                        points[clutch] = (max(4, x - 9), previous)
                clutch = len(points) if marker.opponents > 1 else None
            points.append((x, marker))
        return points

    def marker_at(self, pos):
        # Select by lane for overlapping events. A lone marker gets the full
        # track height to avoid seeking beside its edge during recording.
        centers = {'match': 1.5, 'kill': 5.5, 'clutch': 7.5, 'reaction': 10}
        nearby = [(abs(pos.x() - x), marker) for x, marker in self.marker_points() if abs(pos.x() - x) <= 5]
        if nearby:
            return min(nearby, key=lambda item: (abs(centers[item[1].kind] - pos.y()), item[0]))[1]
        return None

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.markers:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor('#20232b'), 1))
        kills, clutches = [], []
        for x, marker in self.marker_points():
            if marker.kind == 'clutch':
                clutches.append((x, marker.outcome))
            elif marker.kind == 'kill':
                kills.append(x)
            elif marker.kind == 'match':
                painter.setBrush(match_color(marker))
                painter.drawPolygon(QPolygonF([QPointF(x, .5), QPointF(x + 4, 3.5),
                                              QPointF(x, 6.5), QPointF(x - 4, 3.5)]))
            else:
                painter.setBrush(QColor('#58e2dc'))
                painter.drawEllipse(QPointF(x, 8.5), 3, 3)
        # Keep overlapping symbols legible regardless of detection order.
        painter.setBrush(QColor('#ff659c'))
        for x in kills:
            painter.drawPolygon(QPolygonF([QPointF(x - 4, 4), QPointF(x + 4, 4), QPointF(x, 8.5)]))
        painter.setBrush(QColor('#c19aff'))
        for x, outcome in clutches:
            painter.drawRoundedRect(QRectF(x - 4, 6.5, 8, 3), 1, 1)
            if outcome:
                color = '#ff836e' if outcome == 'lost' else '#60e694'
                edge = x - 3.5 if outcome == 'left' else x
                painter.fillRect(QRectF(edge, 7, 3.5, 2), QColor(color))

    def position_value(self, event):
        return QStyle.sliderValueFromPosition(self.minimum(), self.maximum(),
            round(event.position().x()), max(1, self.width() - 1))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.dragging = False
            self.press_x = event.position().x()
            self.pressed_marker = self.marker_at(event.position().toPoint())
            self.setSliderDown(True)
            self.setValue(self.position_value(event))
            self.sliderMoved.emit(self.value())
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.isSliderDown():
            self.dragging |= abs(event.position().x() - self.press_x) >= 3
            self.setValue(self.position_value(event))
            self.sliderMoved.emit(self.value())
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.isSliderDown():
            self.setValue(self.position_value(event))
            self.setSliderDown(False)
            self.pressed_marker = None
            self.dragging = False
            event.accept()
        else:
            super().mouseReleaseEvent(event)


class PlaybackTimeEdit(QLineEdit):
    def __init__(self, parent):
        super().__init__(parent)
        self.scrubbing = False
        self._pressed = False

    @staticmethod
    def scrub_gain(pixels, seconds):
        speed = abs(pixels) / max(.001, seconds)
        return .05 + min(3.0, speed / 350) ** 1.2

    def mousePressEvent(self, event):
        super().mousePressEvent(event)
        if event.button() == Qt.LeftButton:
            self._pressed = True
            self._start_x = self._last_x = event.globalPosition().x()
            self._last_time = time.perf_counter()
            value = self.parentWidget().parse_time(self.text())
            self._drag_value = float(value if value is not None else self.parentWidget().slider.value() / 1000)
            self._drag_origin = self.parentWidget().window_start

    def mouseMoveEvent(self, event):
        if self._pressed and (self.scrubbing or abs(event.globalPosition().x() - self._start_x) >= 4):
            now = time.perf_counter()
            delta = event.globalPosition().x() - self._last_x
            self._drag_value += delta * self.scrub_gain(delta, now - self._last_time)
            self._drag_value = max(0, min(self.parentWidget().slider.maximum() / 1000, self._drag_value))
            self._last_x, self._last_time = event.globalPosition().x(), now
            self.scrubbing = True
            self.setCursor(Qt.SizeHorCursor)
            self.parentWidget().preview_elapsed(self._drag_value)
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._pressed = False
        if self.scrubbing and event.button() == Qt.LeftButton:
            self.scrubbing = False
            self.setCursor(Qt.IBeamCursor)
            self.parentWidget().seek_elapsed(self._drag_value, self._drag_origin)
            self.clearFocus()
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def focusInEvent(self, event):
        self.parentWidget().edit_origin = self.parentWidget().window_start
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.parentWidget().refresh(force=True)


class ReplayRuler(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.seconds = self.duration = 0.0
        self.setFixedHeight(32)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor('#f1f2f5'), 1))
        font = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        font.setPixelSize(10)
        painter.setFont(font)
        center = round(self.seconds)
        for tick in range(center - 10, center + 11):
            if not 0 <= tick <= self.duration:
                continue
            x = self.width() / 2 + (tick - self.seconds) * self.width() / 20
            major = tick % 5 == 0
            painter.drawLine(QPointF(x, 0), QPointF(x, 12 if major else 6))
            if major:
                painter.drawText(QRectF(max(0, min(self.width() - 44, x - 22)), 14, 44, 16), Qt.AlignCenter, ReplayBar.format_time(tick))


class ReplayBar(QWidget):
    def __init__(self, viewer):
        slot = viewer.picture.status_label
        slot.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        super().__init__(slot)
        self.viewer = viewer
        self.setFixedHeight(26)
        self.window_start = self.edit_origin = 0.0
        self.drag_origin = None
        self.preview = ReplayPreview(viewer)
        self.last_update = 0.0
        centered = QHBoxLayout(slot)
        centered.setContentsMargins(0, 0, 0, 0)
        centered.addStretch(1)
        centered.addWidget(self, 0, Qt.AlignCenter)
        centered.addStretch(1)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        timeline = QWidget()
        timeline.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        track = QVBoxLayout(timeline)
        track.setContentsMargins(0, 0, 0, 0)
        track.setSpacing(0)
        self.slider = TimelineSlider(Qt.Horizontal)
        self.slider.setMouseTracking(True)
        self.hover_marker = None
        self.slider.sliderPressed.connect(self.begin_drag)
        self.slider.setMinimumWidth(0)
        self.slider.setFixedHeight(12)
        self.slider.setSingleStep(1000)
        self.slider.setPageStep(10000)
        self.slider.setAccessibleName('整组回看进度')
        self.slider.sliderReleased.connect(self.seek)
        self.slider.sliderMoved.connect(lambda value: self.preview_elapsed(value / 1000))
        track.addWidget(self.slider)
        ticks = QHBoxLayout()
        ticks.setContentsMargins(0, 0, 0, 0)
        self.start_tick, self.middle_tick, self.end_tick = QLabel('00:00'), QLabel('00:00'), QLabel('00:00')
        for label in (self.start_tick, self.middle_tick, self.end_tick):
            label.setFixedHeight(12)
            label.setStyleSheet('font-size: 10px; background: transparent;')
        ticks.addWidget(self.start_tick)
        ticks.addStretch(1)
        ticks.addWidget(self.middle_tick)
        ticks.addStretch(1)
        ticks.addWidget(self.end_tick)
        track.addLayout(ticks)
        self.time_edit = PlaybackTimeEdit(self)
        self.time_edit.setFixedSize(56, 24)
        self.time_edit.setAlignment(Qt.AlignCenter)
        font = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        font.setPixelSize(theme.FONT_CONTROL)
        self.time_edit.setFont(font)
        self.time_edit.setAccessibleName('当前播放时间，可输入调整')
        self.time_edit.setStyleSheet('''QLineEdit {background: transparent; border: 1px solid transparent; border-radius: 6px; padding: 0;}
            QLineEdit:focus {background: qlineargradient(x1:0,y1:0,x2:1,y2:0,
                stop:0 rgba(110,120,135,0), stop:0.5 rgba(110,120,135,85), stop:1 rgba(110,120,135,0));
                border-color: palette(highlight);}''')
        self.time_edit.setToolTip('输入 mm:ss 并按 Enter 跳转；00:00 为当前可回看窗口的起点')
        self.time_edit.returnPressed.connect(self.enter_time)
        self.back = ConsoleIconButton('live', '返回直播', self)
        self.back.setObjectName('TileCtrl')
        self.back.setStyleSheet(f'''QPushButton {{background: transparent; border: none; padding: 0; border-radius: 6px;}}
            QPushButton:hover {{background: {theme.ACCENT_SOFT};}}''')
        self.back.clicked.connect(viewer.return_live)
        layout.addWidget(timeline, 1)
        layout.addWidget(self.time_edit)
        layout.addWidget(self.back)
        self.details = QWidget(viewer.picture)
        self.details.setObjectName('ReplayDetails')
        self.details.setAttribute(Qt.WA_StyledBackground)
        self.details.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.details.setStyleSheet('#ReplayDetails {background: rgba(16, 18, 23, 180); border: none; border-radius: 8px;}'
            ' #ReplayDetails QWidget {background: transparent; border: none;}'
            ' #ReplayDetails QLabel {color: #f1f2f5; background: transparent; font-size: 11px;}')
        detail_layout = QVBoxLayout(self.details)
        detail_layout.setContentsMargins(0, 5, 0, 5)
        detail_layout.setSpacing(2)
        self.detail_position = QLabel()
        self.detail_position.setFont(font)
        self.detail_position.setAlignment(Qt.AlignCenter)
        detail_layout.addWidget(self.detail_position)
        self.ruler = ReplayRuler(self.details)
        detail_layout.addWidget(self.ruler)
        self.details.hide()
        for widget in (viewer.picture.bottom, slot, self, self.slider):
            widget.installEventFilter(self)
        self.refresh(force=True)

    @staticmethod
    def format_time(seconds):
        seconds = max(0, int(seconds))
        return f'{seconds // 60:02d}:{seconds % 60:02d}'

    def clear_marker_preview(self):
        if self.hover_marker is not None:
            self.hover_marker = None
            QToolTip.hideText()
            self.preview.dismiss()

    def hover_highlight(self, pos):
        self.hover_pos = pos
        marker = self.slider.marker_at(pos)
        if marker == self.hover_marker:
            return
        self.clear_marker_preview()
        if marker is None:
            return
        self.hover_marker = marker
        if marker.kind == 'clutch':
            title = f'残局 · 1v{marker.opponents}'
            result = {'won': '获胜', 'lost': '失败', 'left': '左方获胜', 'right': '右方获胜'}.get(marker.outcome)
            if result:
                title += f' · {result}'
            hint = title if result else f'{title}\n胜负未确认'
        elif marker.kind == 'kill':
            title, hint = _kill_description(marker)
        else:
            if marker.kind == 'match':
                title = '比赛高光' if marker.featured else '比赛高光候选'
            else:
                title = '主播反应候选'
            if marker.reason:
                title += f' · {marker.reason}'
            evidence = [f'{marker.rooms} 路响应'] if marker.rooms else []
            if marker.reason and marker.opponents and marker.kills:
                evidence.append(f'独守方在残局中完成 {marker.kills} 次击杀')
            if marker.voices:
                evidence.append(f'{marker.voices} 路音量突增')
            if marker.chat_ratio:
                evidence.append(f'弹幕峰值 {marker.chat_ratio:.1f} 倍')
            hint = f'{title} · 评分 {marker.score}'
            if evidence:
                hint += '\n' + ' · '.join(evidence)
            if marker.reason:
                level = '高光' if marker.featured else '候选'
                title = f'{level} · {marker.reason} · {marker.score} 分'
        caption = f'{title}  {self.format_time(marker.stamp - self.window_start)}'
        self.preview.show_target(marker.stamp, caption, marker=marker)
        action = '录制中，仅可预览' if self.viewer.multi_recorder is not None else '点击提前最多 8 秒回看'
        QToolTip.showText(self.slider.mapToGlobal(pos), f'{hint}\n{action}', self.slider)

    def begin_drag(self):
        self.clear_marker_preview()
        self.drag_origin = self.window_start

    def seek(self):
        marker = self.slider.pressed_marker
        if marker is not None and self.viewer.multi_recorder is not None:
            self.details.hide()
            self.preview.dismiss()
            QToolTip.showText(self.slider.mapToGlobal(QPoint(round(self.slider.press_x), 0)),
                              '录制中，仅可预览高光', self.slider)
            self.refresh(force=True)
        elif marker is not None and not self.slider.dragging:
            self.details.hide()
            self.preview.dismiss()
            replay = self.viewer.replay
            if replay.seek_target(marker.stamp, time.monotonic(), self.viewer.replay_histories()) == marker.stamp:
                self.viewer.seek_replay(marker.stamp - 8)
            else:
                self.refresh(force=True)
        else:
            self.seek_elapsed(self.slider.value() / 1000, self.drag_origin)
        self.drag_origin = None

    def seek_elapsed(self, seconds, origin=None):
        self.details.hide()
        self.preview.dismiss()
        if seconds * 1000 >= self.slider.maximum() - 200:
            self.viewer.return_live()
        else:
            self.viewer.seek_replay((self.window_start if origin is None else origin) + seconds)

    def show_preview(self, seconds, origin=None):
        if not self.slider.isSliderDown() or not self.slider.dragging:
            self.preview.dismiss()
            return
        stamp = (self.window_start if origin is None else origin) + seconds
        self.preview.show_target(stamp, f'{self.format_time(seconds)} / {self.format_time(self.slider.maximum() / 1000)}')

    def preview_elapsed(self, seconds):
        origin = self.time_edit._drag_origin if self.time_edit.scrubbing else self.drag_origin
        self.show_preview(seconds, origin)
        self.time_edit.setText(self.format_time(seconds))
        self.slider.setValue(round(seconds * 1000))
        whole, millis = divmod(round(seconds * 1000), 1000)
        self.detail_position.setText(f'{self.format_time(whole)}.{millis:03d}  /  {self.format_time(self.slider.maximum() / 1000)}')
        self.ruler.seconds = seconds
        self.ruler.duration = self.slider.maximum() / 1000
        self.ruler.update()
        self._position_details()
        self.details.show()
        self.details.raise_()

    def _position_details(self):
        # A transparent playback bar is a separate top-level window on Windows.
        picture = self.details.parentWidget()
        position = picture.mapFromGlobal(self.slider.mapToGlobal(QPoint()))
        self.details.setGeometry(position.x(), max(0, position.y() - 72), self.slider.width(), 66)

    def eventFilter(self, watched, event):
        if watched is self.slider:
            if event.type() == QEvent.MouseMove and not self.slider.isSliderDown():
                self.hover_highlight(event.position().toPoint())
            elif event.type() == QEvent.ToolTip and self.hover_marker is not None:
                return True
            elif event.type() in (QEvent.Leave, QEvent.Hide, QEvent.Resize):
                self.clear_marker_preview()
        if event.type() in (QEvent.Move, QEvent.Resize) and self.details.isVisible():
            self._position_details()
        return super().eventFilter(watched, event)

    @staticmethod
    def parse_time(text):
        parts = text.strip().split(':')
        if not 1 <= len(parts) <= 3 or not all(part.isdigit() for part in parts):
            return None
        if len(parts) > 1 and not all(int(part) < 60 for part in parts[1:]):
            return None
        return sum(int(part) * 60 ** index for index, part in enumerate(reversed(parts)))

    def enter_time(self):
        seconds = self.parse_time(self.time_edit.text())
        origin = self.edit_origin if self.time_edit.hasFocus() else self.window_start
        if seconds is None or seconds * 1000 > self.slider.maximum():
            QToolTip.showText(self.time_edit.mapToGlobal(self.time_edit.rect().bottomLeft()),
                '请输入可用范围内的时间，例如 02:30', self.time_edit)
            return
        self.seek_elapsed(seconds, origin)
        self.time_edit.clearFocus()
        self.refresh(force=True)

    def refresh(self, force=False):
        now = time.monotonic()
        if not force and now - self.last_update < .25:
            return
        self.last_update = now
        self.setVisible(bool(self.viewer.rows))
        width = max(44, round(self.parentWidget().width() * 2 / 3))
        self.setFixedWidth(width)
        self.time_edit.setVisible(width >= 130)
        self.middle_tick.setVisible(width >= 210)
        self.end_tick.setVisible(width >= 130)
        self.back.setVisible(width >= 210)
        timeline = self.viewer.replay
        histories = self.viewer.replay_histories()
        bounds = timeline.available(now, histories)
        self.window_start = bounds[0] if bounds else now
        duration = min(timeline.seconds, max(0, now - self.window_start)) if bounds else 0
        enabled = duration > .5 and self.viewer.running
        if not enabled:
            self.preview.dismiss()
        self.slider.setEnabled(enabled)
        self.time_edit.setEnabled(enabled)
        self.back.setEnabled(timeline.active)
        self.slider.setToolTip(f'当前可回看 {self.format_time(duration)}，最多 {timeline.seconds // 60} 分钟')
        current = max(0, min(duration, now - timeline.delay - self.window_start))
        if not self.slider.isSliderDown() and not self.time_edit.scrubbing:
            self.slider.setRange(0, round(duration * 1000))
            self.slider.setValue(round(current * 1000))
            bounds_cache = {}
            markers = tuple((round((m.stamp - self.window_start) * 1000), m) for m in timeline.highlights.markers
                            if enabled and self.window_start <= m.stamp <= bounds[1]
                            and timeline.valid(m.stamp, timeline.shifts_at(m.stamp), histories, bounds_cache))
            if markers != self.slider.markers:
                self.slider.markers = markers
                self.slider.update()
                hovered = self.hover_marker
                if hovered is not None:
                    marker = self.slider.marker_at(self.hover_pos)
                    if marker != hovered:
                        if (marker and marker.kind == hovered.kind and marker.kind in ('clutch', 'kill', 'match')
                                and marker.stamp == hovered.stamp):
                            self.hover_highlight(self.hover_pos)
                        else:
                            self.clear_marker_preview()
        if not self.time_edit.hasFocus() and not self.slider.isSliderDown():
            self.time_edit.setText(self.format_time(current))
        self.middle_tick.setText(self.format_time(duration / 2))
        self.end_tick.setText(self.format_time(duration))

    def hideEvent(self, event):
        self.clear_marker_preview()
        self.details.hide()
        self.preview.dismiss()
        super().hideEvent(event)
