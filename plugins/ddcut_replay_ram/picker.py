"""Multi-select replay rooms using the host's sidebar button and wall preview."""
from contextlib import ExitStack

from PySide6.QtCore import QSize
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QLabel, QScrollArea, QVBoxLayout, QWidget)

from ddm.toolbar_panel import ToolbarPanel
from ddm.wall_replay_dialog import ReplaySelection, ReplayWallPreview

from .portable_playback import replace_instance


class ReplayPicker:
    def __init__(self, host, plugin):
        self.host = host
        self.plugin = plugin
        self.replay = host.wall_replay
        self.hooks = ExitStack()
        signal = host.sidebar.replayRequested
        original = self.replay.choose
        choose = self.choose
        signal.disconnect(original)
        self.hooks.callback(signal.connect, original)
        signal.connect(choose)
        self.hooks.callback(signal.disconnect, choose)
        replace_instance(self.hooks, self.replay, 'choose', choose)

    def close(self):
        if self.replay.dialog is not None:
            self.replay.dialog.reject()
        self.hooks.close()

    def choose(self):
        if self.replay.dialog is not None:
            self.replay.dialog.reject()
            return
        sidebar = self.host.sidebar
        if not sidebar.replay_button.isVisible():
            return
        dialog = self.replay.dialog = RoomSelection(self.host, self.replay._wall_rooms(), self.plugin)

        def finished(result):
            self.replay.dialog = None
            if result == QDialog.Accepted:
                self.plugin.apply_rooms(dialog.selected_rooms(), dialog.options)
            dialog.deleteLater()

        dialog.finished.connect(finished)
        size = self.replay.picker_size
        panel = ToolbarPanel(dialog, self.host, sidebar.replay_button, below=sidebar.side == 'top',
                             preferred_size=QSize(*size) if size else QSize(455, 455),
                             remember_size=self.replay._remember_picker_size)
        if panel.attach():
            dialog.show()
            dialog.activateWindow()


class RoomSelection(QDialog):
    def __init__(self, host, rooms, plugin):
        super().__init__(host)
        self.setWindowTitle('直播回放')
        layout = QVBoxLayout(self)
        hint = QLabel('勾选需要持续缓存的直播间，可多选。暂时下墙或未开播的房间会保留选择。', self)
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.preview = ReplayWallPreview(self)
        self.checks = {}
        selected = plugin.selected_rooms
        faces = {str(item.room.get('room_id')): item.thumb.face_pixmap() for item in host.sidebar.items()}
        ReplaySelection._add_wall_cells(self, host.wall, rooms, selected, faces)
        if self.preview.cells:
            layout.addWidget(self.preview)
        remaining = (set(rooms) | selected) - self.checks.keys()
        if remaining:
            scroll = QScrollArea(self, widgetResizable=True)
            scroll.setMinimumHeight(56)
            contents = QWidget(scroll)
            items = QVBoxLayout(contents)
            for room in sorted(remaining):
                tile = rooms.get(room)
                name = str(tile.room.get('uname') or room) if tile is not None else f'房间 {room}（暂未上墙）'
                check = QCheckBox(name, contents)
                check.setChecked(room in selected)
                self.checks[room] = check
                items.addWidget(check)
            scroll.setWidget(contents)
            layout.addWidget(scroll, 1)
        if not self.checks:
            layout.addWidget(QLabel('当前没有可选择的直播间', self))
        self.options = plugin.duration_options(self)
        layout.addWidget(self.options)
        for check in self.checks.values():
            check.toggled.connect(self._estimate_selection)
        self._estimate_selection()
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        self.confirm = buttons.button(QDialogButtonBox.Ok)
        self.confirm.setText('确认')
        buttons.button(QDialogButtonBox.Cancel).setText('取消')
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _estimate_selection(self):
        self.options.set_selection_count(len(self.selected_rooms()))

    def selected_rooms(self):
        return tuple(room for room, check in self.checks.items() if check.isChecked())
