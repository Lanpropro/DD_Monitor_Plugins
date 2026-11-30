"""Install the live-recording marker in the host's managed tile controls."""
from collections import defaultdict
import time
from weakref import WeakSet

from PySide6.QtCore import QByteArray, QPoint, QPointF, QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QWidget

from ddm import motion, theme
from ddm.playback_controls import TileButton
from ddm.plugins import TileControl
from ddm.room_artwork import room_platform
from ddm.sidebar_navigation import PATHS

from .shortcut_bindings import sequence


LABEL = '添加切片录制标记'


def room_key(room):
    room_id = str(room.get('room_id') or '')
    return (room.get('platform') or room_platform(room), room_id) if room_id else None


class LiveMarkerControls:
    def __init__(self, preferences, enabled=False, *, notify):
        self.preferences = preferences
        self.notify = notify
        self.enabled = enabled
        self.controls = WeakSet()
        self.sessions = WeakSet()
        self.completed = []

    def make_control(self, context):
        control = LiveMarkerControl(context, self)
        self.controls.add(control)
        return control

    def sync(self):
        sessions = defaultdict(list)
        if self.enabled and self.controls:
            for session in self.sessions:
                key = room_key(session.room)
                if key is not None and session.can_add_live_marker():
                    sessions[key].append(session)
        for control in tuple(self.controls):
            available = sessions.get(control.room, ())
            control.show_button(len(available) == 1)

    def mark(self, room):
        if not self.enabled:
            return
        timestamp = time.time()
        sessions = [session for session in self.sessions
                    if room_key(session.room) == room and session.can_add_live_marker()]
        if len(sessions) != 1:
            self.sync()
            return
        try:
            return sessions[0].add_live_marker(timestamp)
        except OSError as error:
            self.notify(f'直播标记保存失败：{error}', kind='warning')


class LiveMarkerButton(TileButton):
    def __init__(self):
        super().__init__()
        self.setObjectName('TileCtrl')
        self.setProperty('tileButton', True)
        self.setProperty('ddcutLiveMarker', True)
        self.setFixedSize(26, 26)
        self.setFocusPolicy(Qt.TabFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName(LABEL)
        self.setToolTip(LABEL)
        self.confirmation = None

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        self._scale_press(painter)
        center = QRectF(self.rect()).center()
        color = self.icon_color() if hasattr(TileButton, 'icon_color') else self.palette().buttonText().color()
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
               f'stroke="{color.name()}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
               f'{PATHS["pin"]}</svg>')
        QSvgRenderer(QByteArray(svg.encode())).render(painter, QRectF(center.x() - 9, center.y() - 9, 18, 18))

    def show_feedback(self):
        if self.confirmation is None:
            self.confirmation = MarkerConfirmation(self)
        self.confirmation.flash()

    def clear_feedback(self):
        if self.confirmation is not None:
            self.confirmation.dismiss()

    def hideEvent(self, event):
        self.clear_feedback()
        super().hideEvent(event)


class MarkerConfirmation(QWidget):
    """A checkmark painted from the pin's center to its resting point above it."""

    SIZE = 30
    GAP = 5
    OVERSHOOT_PAD = 8

    def __init__(self, anchor):
        super().__init__(anchor, Qt.ToolTip | Qt.FramelessWindowHint
                         | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.lift_distance = (anchor.height() + self.SIZE) // 2 + self.GAP
        # Keep the native window fixed while the painted badge travels.
        self.setFixedSize(self.SIZE, self.OVERSHOOT_PAD + self.SIZE + self.lift_distance)
        self.setAccessibleName('已添加切片录制标记')
        self.lift_progress = 1.
        self.lift_animation = QVariantAnimation(self)
        self.lift_animation.setDuration(motion.SWITCH_TRANSITION_MS)
        self.lift_animation.setEasingCurve(motion.SWITCH_TRANSITION_EASING)
        self.lift_animation.setStartValue(0.)
        self.lift_animation.setEndValue(1.)
        self.lift_animation.valueChanged.connect(self.set_lift_progress)
        self.strength = 0.
        self.animation = QVariantAnimation(self)
        self.animation.setDuration(motion.CONTROL_FEEDBACK_MS)
        self.animation.setEasingCurve(motion.THEME_WAVE_EASING)
        self.animation.valueChanged.connect(self.set_strength)
        self.animation.finished.connect(self.hide_when_faded)
        self.hold = QTimer(self, singleShot=True, interval=560)
        self.hold.timeout.connect(self.fade)

    def flash(self):
        anchor = self.parentWidget()
        self.move(anchor.mapToGlobal(QPoint((anchor.width() - self.width()) // 2,
                                            -self.SIZE - self.GAP - self.OVERSHOOT_PAD)))
        self.lift_animation.stop()
        self.animation.stop()
        self.animated = motion.enabled()
        self.set_lift_progress(0. if self.animated else 1.)
        self.set_strength(.50 if self.animated else 1.)
        self.show()
        if self.animated:
            self.lift_animation.start()
            self.transition_to(1.)
        self.hold.start()

    def set_lift_progress(self, progress):
        self.lift_progress = progress
        self.update()

    def transition_to(self, target):
        self.animation.setStartValue(self.strength)
        self.animation.setEndValue(target)
        self.animation.start()

    def set_strength(self, strength):
        self.strength = strength
        self.update()

    def fade(self):
        if self.animated:
            self.transition_to(0.)
        else:
            self.dismiss()

    def hide_when_faded(self):
        if self.strength == 0.:
            self.hide()

    def dismiss(self):
        self.hold.stop()
        self.lift_animation.stop()
        self.animation.stop()
        self.hide()

    def badge_center(self):
        radius = self.SIZE / 2
        return QPointF(radius, self.OVERSHOOT_PAD + radius + (1 - self.lift_progress) * self.lift_distance)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setOpacity(self.strength)
        painter.translate(self.badge_center())
        scale = .84 + .16 * min(1., self.lift_progress)
        painter.scale(scale, scale)
        painter.setPen(QPen(QColor(255, 255, 255, 45), 1.))
        painter.setBrush(QColor(27, 29, 32, 235))
        painter.drawEllipse(QPointF(), 13.5, 13.5)
        painter.setPen(QPen(QColor(theme.SUCCESS).lighter(150), 2.3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.drawPolyline(QPolygonF([QPointF(-5.5, 0), QPointF(-1.8, 3.8), QPointF(5.8, -4.5)]))


class LiveMarkerControl(TileControl):
    placement = 'before_recording'

    def __init__(self, context, controller):
        button = LiveMarkerButton()
        button.hide()
        super().__init__(button, minimum_width=button.width(), preferred_width=button.width())
        self.context = context
        self.controller = controller
        self.room = room_key(context.room)
        button.clicked.connect(self.mark)

    def set_room(self, room):
        key = room_key(room)
        if key != self.room:
            self.widget.clear_feedback()
        self.room = key
        self.controller.sync()

    def show_button(self, visible):
        if self.widget.isHidden() == visible:
            self.widget.setVisible(visible)
            self.context.invalidate_layout()

    def mark(self):
        if self.room is None:
            return
        if self.controller.mark(self.room) is not None:
            self.widget.show_feedback()

    def shortcut_sequence(self):
        return sequence(self.controller.preferences, 'live_mark')

    def activate_shortcut(self):
        self.widget.click()

    def shutdown(self):
        self.controller.controls.discard(self)
