"""Adapter for free-placement walls, whose events arrive on the wall itself."""
from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QMenu


def video_cells(wall):
    grid = getattr(wall, 'snap_grid', None)
    return grid.cells() if grid is not None and grid.size else None


def sync_visibility(wall):
    grid = getattr(wall, 'snap_grid', None)
    if grid is not None and grid.size:
        grid.sync_visibility()


class CustomGridEvents(QObject):
    def __init__(self, plugin, wall):
        super().__init__(wall)
        self.plugin = plugin
        wall.installEventFilter(self)

    def eventFilter(self, wall, event):
        kind = event.type()
        if kind not in (QEvent.Type.ContextMenu, QEvent.Type.Drop):
            return False
        grid = wall.snap_grid
        if self.plugin._shutting_down or not grid.interactive():
            return False
        if kind == QEvent.Type.ContextMenu:
            point = event.pos()
            unit = grid.vacant_unit_at(point)
            if unit is None:
                return False
            tile = self.tile_at_unit(wall, unit)
            if tile not in self.plugin._playback_tiles():
                return False
            menu = QMenu(wall)
            add = menu.addAction('添加稍后再看视频…')
            add.triggered.connect(lambda: self.open_picker(wall, point, tile))
            menu.addAction('添加弹幕格', lambda: grid.add_danmaku(point))
            menu.aboutToHide.connect(menu.deleteLater)
            menu.popup(event.globalPos())
            event.accept()
            return True
        if kind == QEvent.Type.Drop and event.mimeData().hasFormat('application/x-ddm-tile'):
            plan = grid._placement(event.mimeData(), event.position().toPoint())
            source, target = getattr(plan, 'source', None), getattr(plan, 'destination', None)
            if source is not None and target is not None:
                if self.plugin.presentation.swap_video_tiles(source, target):
                    for tile in (source, target):
                        tile.state_control.pending_grid_aspect = None
                    event.acceptProposedAction()
                    return True
        return False

    def open_picker(self, wall, point, tile):
        unit = wall.snap_grid.vacant_unit_at(point)
        if (unit is not None and self.tile_at_unit(wall, unit) is tile
                and tile in self.plugin._playback_tiles()):
            self.plugin._show_page(pick_tile=tile)

    @staticmethod
    def tile_at_unit(wall, unit):
        row, column = unit[:2]
        index = next(i for i, cell in enumerate(wall.snap_grid.cells()) if cell is not None
                     and cell[0] <= row < cell[0] + cell[2]
                     and cell[1] <= column < cell[1] + cell[3])
        return wall.pane_danmaku.cell_tiles().get(index)
