"""Read-only spatial snapshot of host cells; never capture a native video surface."""
from dataclasses import dataclass
from PySide6.QtCore import QRect, QRectF
from ddm import layouts, resize_layout
from .custom_grid import video_cells


@dataclass
class PlacementCell:
    index: int
    rect: QRectF
    target: object
    title: str
    kind: str
    identity: str = ''
    image: object = None


@dataclass
class PlacementSnapshot:
    title: str
    aspect: float
    cells: list

    def signature(self):
        return tuple((cell.index, id(cell.target), cell.kind, cell.identity,
                      cell.rect.x(), cell.rect.y(), cell.rect.width(), cell.rect.height()) for cell in self.cells)


def _normalized_rectangles(rectangles, area):
    width, height = area.width(), area.height()
    return {index: QRectF((rect.x() - area.x()) / width, (rect.y() - area.y()) / height,
                          rect.width() / width, rect.height() / height)
            for index, rect in rectangles.items()}


def _layout_rectangles(wall):
    control = getattr(wall, 'layout_control', None)
    if free_page := getattr(wall, 'free_page', None):
        area = wall._corner_area()
        if area.isEmpty():
            return free_page.name, 16 / 9, {}
        present = getattr(control, 'free_presentation', None)
        presentation = present(area) if callable(present) else free_page
        rects = presentation.geometry(area, layouts.is_portrait_layout(wall.layout_id))
        return free_page.name, area.width() / area.height(), _normalized_rectangles(rects, area)

    preset = layouts.BY_ID.get(wall.layout_id)
    if not preset or not preset.get('spec'):
        return '当前布局不可用', 16 / 9, {}
    rows, columns, cells = preset['spec']
    grid_cells = video_cells(wall)
    if grid_cells is not None:
        cells = grid_cells
        area = wall._corner_area()
        aspect = max(1, area.width()) / max(1, area.height())
    else:
        aspect = 16 / 9
    rectangles = {}
    for index, cell in enumerate(cells):
        if cell is not None:
            row, col, row_span, col_span = cell
            rectangles[index] = QRectF(col / columns, row / rows, col_span / columns, row_span / rows)
    if grid_cells is None and control is not None and (wall.layout_id == 'corner' or wall.layout_id in wall._partitions):
        tree, weights, _widgets, minimum, defaults = control.border_model()
        width, height = max(1, wall.width()), max(1, wall.height())
        area = QRect(0, 0, width, height)
        rects, _dividers = resize_layout.geometry(tree, area, wall.grid.spacing(),
                                                minimum, weights, defaults)
        rectangles.update(_normalized_rectangles(rects, area))
        aspect = width / height
    return preset['name'], aspect, rectangles


def snapshot_wall(wall, candidates, binding_for, cover_for):
    if wall is None:
        return PlacementSnapshot('当前布局不可用', 16 / 9, [])
    title, aspect, rectangles = _layout_rectangles(wall)
    if not rectangles:
        return PlacementSnapshot(title, aspect, [])
    panes = wall.pane_danmaku
    tiles = panes.cell_tiles()
    chats = panes.bindings()
    result = []
    for index, rect in rectangles.items():
        tile = tiles.get(index)
        if index in chats:
            source = chats[index]
            name = str((getattr(source, 'room', None) or {}).get('uname') or '')
            result.append(PlacementCell(index, rect, None, '弹幕' + (' · ' + name if name else ''), 'chat'))
            continue
        if tile is None or tile not in candidates:
            result.append(PlacementCell(index, rect, None, '不可用', 'unavailable'))
            continue
        binding = binding_for(tile)
        room = getattr(tile, 'room', None) or {}
        occupied = bool(room.get('room_id') or binding)
        cell_title = str(binding.item.title if binding else room.get('uname') or room.get('title') or '空视频格')
        image = cover_for(binding.item.cover_url) if binding else None
        if image is None and occupied:
            cover = getattr(tile, 'cover', None)
            image = cover.pixmap() if cover is not None else None
        result.append(PlacementCell(index, rect, tile, cell_title, 'video' if occupied else 'empty',
                                    str(binding.bvid if binding else room.get('room_id') or ''), image))
    return PlacementSnapshot(title, aspect, result)
