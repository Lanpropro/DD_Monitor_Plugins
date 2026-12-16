"""F1 telemetry disclosure and display preference for the shared chat pane."""
import os

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QComboBox, QFrame, QLabel, QVBoxLayout

from .live_tower import LiveTower
from .match_presentation import MatchPresentation
from .match_provider import MatchTelemetry
from .native_alignment import NativeAlignment
from .native_crops import NativeCrops
from .native_replay import NativeReplay
from .tower_controls import TelemetryButton


DISPLAY_MODES = (
    ('both', '遥测＋弹幕'),
    ('telemetry', '仅遥测'),
    ('chat', '仅弹幕'),
)
DISPLAY_SETTING = 'right_pane_display'


class TelemetryDivider(QFrame):
    def __init__(self, tools):
        super().__init__(tools.panel)
        self.tools = tools
        self.setFixedHeight(7)
        self.setCursor(Qt.SizeVerCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName('调整遥测和弹幕高度')
        self.setToolTip('拖动或按 Ctrl＋上下方向键调整遥测和弹幕的高度')
        self.setStyleSheet('QFrame { margin: 3px 10px; background: palette(mid); }'
                           'QFrame:hover, QFrame:focus { background: palette(highlight); }')

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return super().mousePressEvent(event)
        self.setFocus(Qt.MouseFocusReason)
        event.accept()

    def mouseMoveEvent(self, event):
        if not event.buttons() & Qt.LeftButton:
            return super().mouseMoveEvent(event)
        tools = self.tools
        y = tools.panel.mapFromGlobal(event.globalPosition().toPoint()).y() - tools.tower_pane.y()
        height = tools.tower_pane.height() + tools.panel.body.height()
        tools.set_share(round(100 * y / max(1, height)))
        event.accept()

    def event(self, event):
        if (event.type() in (QEvent.ShortcutOverride, QEvent.KeyPress)
                and event.modifiers() == Qt.ControlModifier
                and event.key() in (Qt.Key_Up, Qt.Key_Down)):
            event.accept()
            if event.type() == QEvent.KeyPress:
                self.tools.set_share(self.tools.share + (3 if event.key() == Qt.Key_Down else -3))
            return True
        return super().event(event)


class RaceTools(QObject):
    def __init__(self, context, match):
        super().__init__(match)
        self.context = context
        self.match = match
        self.panel = match.panel
        self.layout = self.panel.layout()
        self.share = 45
        match.race_event_alignment = True
        match.alignment_search_seconds = 300
        self.match_toggle_independent = match.toggle_independent
        match.toggle_independent = self.toggle_independent

        self.presentation = MatchPresentation(match)
        self.native_crops = NativeCrops(match)
        self.native_replay = NativeReplay(match)
        self.native_crops.preview = self.native_replay.preview
        self.native_alignment = NativeAlignment(context, match, self.native_crops)
        self.presentation.offset_lock = self.native_alignment.offset_lock
        self.playback = MatchTelemetry(match, self.native_crops)
        self.toggle = TelemetryButton('trophy', '展开遥测')
        self.toggle.setFixedSize(self.panel.count.sizeHint().height(), self.panel.count.sizeHint().height())
        header = self.panel.header.layout()
        header.insertWidget(header.indexOf(self.panel.count), self.toggle, 0, Qt.AlignVCenter)
        self.toggle.setCheckable(True)
        self.toggle.setFocusPolicy(Qt.StrongFocus)
        self.toggle.toggled.connect(self.update_visibility)

        tower_pane = QFrame(self.panel)
        tower_pane.setObjectName('F1TelemetryPane')
        tower_layout = QVBoxLayout(tower_pane)
        tower_layout.setContentsMargins(10, 0, 10, 4)
        self.live_tower = LiveTower(match, self.playback)
        tower_layout.addWidget(self.live_tower)
        self.tower_pane = tower_pane
        self.divider = TelemetryDivider(self)
        self.layout.insertWidget(1, tower_pane, self.share)
        self.layout.insertWidget(2, self.divider)
        self.set_share(self.share)

        value = context.setting(DISPLAY_SETTING, 'both')
        self.mode = value if value in (mode for mode, _ in DISPLAY_MODES) else 'both'
        self.update_visibility()
        match.match_settings_button.clicked.connect(self.add_settings_section)
        self.monitor = None
        if os.environ.get('DDM_F1_MONITOR') == '1':
            from .monitor import install
            self.monitor = install(self)

    def toggle_independent(self, room_id):
        match = self.match
        if match.native_main is None and not self.native_alignment.offset_lock.isChecked():
            return self.match_toggle_independent(room_id)
        if room_id not in match.independent_playback:
            self.match_toggle_independent(room_id)
            if room_id in match.independent_playback:
                button = match.rows[room_id].independent
                button.setToolTip('恢复主画面手动偏移')
                button.setAccessibleName(button.toolTip())
            return
        # Retain the current manual offsets when automatic matching is disabled by the lock.
        del match.independent_playback[room_id]
        match.independent_shifts.pop(room_id, None)
        match.rows[room_id].refresh_status()
        match.render()

    def add_settings_section(self):
        dialog = self.match.match_settings
        if dialog.findChild(QComboBox, 'F1RightPaneDisplay') is not None:
            return
        section, grid = dialog._section('F1 Play')
        mode = QComboBox(section)
        mode.setObjectName('F1RightPaneDisplay')
        label = QLabel('右栏显示', section)
        label.setBuddy(mode)
        mode.setAccessibleName(label.text())
        for value, text in DISPLAY_MODES:
            mode.addItem(text, value)
        mode.setCurrentIndex(mode.findData(self.mode))
        mode.currentIndexChanged.connect(lambda _index: self.set_mode(mode.currentData()))
        grid.addWidget(label, 0, 0)
        grid.addWidget(mode, 0, 1)
        dialog.page.widget().layout().insertWidget(0, section)

    def set_mode(self, mode):
        self.mode = mode
        self.context.set_setting(DISPLAY_SETTING, mode)
        self.match.set_chat_visible(True)
        self.update_visibility()

    def update_visibility(self):
        expanded = self.toggle.isChecked()
        chat = self.mode != 'telemetry'
        telemetry = self.mode == 'telemetry' or (self.mode == 'both' and expanded)
        label = '收起遥测' if expanded else '展开遥测'
        self.toggle.setToolTip(label)
        self.toggle.setAccessibleName(label)
        self.toggle.setVisible(self.mode == 'both')
        drawer = getattr(self.panel, 'super_chat_drawer', None)
        if not chat and drawer is not None and drawer.opened:
            drawer.toggle()
        self.panel.header.setVisible(chat)
        self.panel.body.setVisible(chat)
        self.match.send_console.setVisible(chat)
        self.tower_pane.setVisible(telemetry)
        self.divider.setVisible(chat and telemetry)

    def set_share(self, share):
        self.share = min(78, max(20, share))
        self.layout.setStretchFactor(self.tower_pane, self.share)
        self.layout.setStretchFactor(self.panel.body, 100 - self.share)
