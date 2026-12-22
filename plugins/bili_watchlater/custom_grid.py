"""Adapter for free-placement walls, whose events arrive on the wall itself."""
from PySide6.QtCore import QEvent, QMimeData, QObject
from PySide6.QtWidgets import QMenu
from .models import VOD_MIME


def video_cells(wall):
    grid = getattr(wall, 'snap_grid', None)
    return grid.cells() if grid is not None and grid.size else None


def sync_visibility(wall):
    grid = getattr(wall, 'snap_grid', None)
    if grid is not None and grid.size:
        grid.sync_visibility()


def move_to_vacancy(wall, source, target):
    """Move the existing player like a wall drag. Empty grid tiles are hidden."""
    grid = getattr(wall, 'snap_grid', None)
    if grid is None or not grid.interactive() or getattr(wall, '_sidebar_animating', False):
        return False
    bvid = source.room.get('watchlater_bvid')
    if (not bvid or source.room.get('room_id') != bvid
            or target.room.get('room_id') or target.room.get('watchlater_bvid')):
        return False
    panes = wall.pane_danmaku
    origin = panes.cell_for_tile(source)
    destination = panes.cell_for_tile(target)
    rect = panes.rectangles.get(destination)
    if origin is None or rect is None or rect.isEmpty() or grid.vacant_unit_at(rect.center()) is None:
        return False
    # Anchor the original footprint at the selected cell. The host handles
    # multi-cell bounds, persisted layout and position-specific settings.
    mime = QMimeData()
    mime.setData('application/x-ddm-tile', bvid.encode())
    mime.setData('application/x-ddm-grid-grab', bytes((origin, 0, 0)))
    return grid.drop(mime, rect.center())


class CustomGridEvents(QObject):
    def __init__(self, plugin, wall):
        super().__init__(wall)
        self.plugin = plugin
        self._guide_active = False
        wall.installEventFilter(self)

    def clear_guide(self):
        if self._guide_active:
            self.parent().snap_grid.hide_drag_guide()
            self._guide_active = False

    def show_guide(self, tile):
        wall = self.parent()
        grid = wall.snap_grid
        interactive = grid.interactive()
        if not interactive and (getattr(wall, 'free_page', None) is None
                                or wall.fullscreen_tile is not None
                                or wall.picture_in_picture_tiles is not None):
            self.clear_guide()
            return
        panes = wall.pane_danmaku
        # Empty snap-grid tiles are hidden and retain their previous geometry.
        target = panes.rectangles.get(panes.cell_for_tile(tile))
        if target is None or not hasattr(grid, 'present_drag_guide'):
            self.clear_guide()
            return
        grid.present_drag_guide(grid.drag_units() if interactive else (), target, action='move')
        self._guide_active = True

    def eventFilter(self, wall, event):
        kind = event.type()
        if kind in (QEvent.Type.DragLeave, QEvent.Type.Drop, QEvent.Type.Hide):
            self.clear_guide()
        drag_events = (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop)
        if kind not in (QEvent.Type.ContextMenu, *drag_events):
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
            menu.addAction('通过链接播放…', lambda: self.plugin.links.prompt(tile))
            menu.addAction('添加弹幕格', lambda: grid.add_danmaku(point))
            menu.aboutToHide.connect(menu.deleteLater)
            menu.popup(event.globalPos())
            event.accept()
            return True
        mime = event.mimeData()
        point = event.position().toPoint()
        if mime.hasFormat(VOD_MIME):
            unit = grid._unit_at(point)
            tile = self.tile_at_unit(wall, unit) if unit is not None else None
            if tile is None or tile not in self.plugin._playback_tiles():
                self.clear_guide()
                event.ignore()
                return True
            event.acceptProposedAction()
            if kind == QEvent.Type.Drop:
                bvid = bytes(mime.data(VOD_MIME)).decode('utf-8', 'ignore').strip()
                self.plugin._on_video_dropped(tile, bvid)
            else:
                self.show_guide(tile)
            return True
        if mime.hasUrls() or mime.hasText():
            unit = grid._unit_at(point)
            tile = self.tile_at_unit(wall, unit) if unit is not None else None
            if self.plugin.links.drag(tile, event):
                return True
        if kind == QEvent.Type.Drop and mime.hasFormat('application/x-ddm-tile'):
            plan = grid._placement(mime, point)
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
        index = next((i for i, cell in enumerate(wall.snap_grid.cells()) if cell is not None
                      and cell[0] <= row < cell[0] + cell[2]
                      and cell[1] <= column < cell[1] + cell[3]), None)
        return wall.pane_danmaku.cell_tiles().get(index)
