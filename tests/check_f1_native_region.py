"""Exercise IPTV comparison regions with the store 2.1 Qt editor and cards."""
import argparse
from concurrent.futures import Future
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock
from zipfile import ZipFile


def check():
    from PySide6.QtCore import QRectF
    from PySide6.QtWidgets import QApplication, QCheckBox, QWidget
    from f1_play.native_crops import NativeCrops
    from match_sync.canvas import Canvas
    from match_sync.comparison import ComparisonPanel

    app = QApplication.instance() or QApplication([])

    class Workspace(QWidget):
        __module__ = 'match_sync.test_adapter'

        def choose_crop(self, *_args, **_kwargs):
            return 'ordinary'

        def _apply_crop_quality(self):
            pass

        def _native_controls(self, _selected):
            pass

    match = Workspace()
    row = SimpleNamespace(room_id='native', crop=(0., 0., 1., 1.), crop_editor=None, region_editor=None,
                          decoder=None, paused=False, actual_position=42., label=lambda: 'IPTV',
                          playback_status=lambda: '播放中', color='#ddd')
    player = Mock()
    match.native_picture = SimpleNamespace(row=row, player=player, epoch=1, origin=100., release=Mock())
    match.rows = {row.room_id: row}
    match.native_main = row
    match.alignment = SimpleNamespace(reference=row.room_id, automatic=False)
    match.running = True
    match.skin_visible = False
    match.canvas = Canvas()
    match.compare = QCheckBox()
    match.floating_crops = {}
    match.comparison_panel = ComparisonPanel(match)
    match.changed = Mock()
    match.show_comparison = lambda _key: match.compare.setChecked(True)
    match.context = SimpleNamespace(notify=Mock())
    adapter = NativeCrops(match)
    image = dict(format='bgr0', w=32, h=16, stride=128, data=bytes((15, 40, 230, 17)) * 512)
    shifts = {row.room_id: 0.}

    def start_capture():
        adapter.next_frame = 0.
        adapter.render()

    def open_region():
        future = Future()
        player.request_video_frame.return_value = future
        adapter.next_frame = 0.
        match.choose_crop(row)
        assert row.region_editor is None and adapter.pending is future
        future.set_result(image)
        adapter.render()
        assert row.region_editor is not None
        return row.region_editor

    try:
        start_capture()
        assert player.request_video_frame.call_count == 0
        assert match.choose_crop(SimpleNamespace()) == 'ordinary'
        dialog = open_region()
        assert match.choose_crop(row) is dialog
        canvas = dialog.findChild(Canvas)
        assert canvas.image.width() == 32 and canvas.image.height() == 16
        canvas.crop = QRectF(.25, .125, .5, .5)
        dialog.accept()
        assert row.crop == (.25, .125, .5, .5)
        assert match.compare.isChecked()
        adapter.stock_heading = Mock(wraps=adapter.stock_heading)
        match.comparison_panel.render(0., shifts)
        adapter.stock_heading.assert_called_once_with('偏移对照 · 主画面与解说画面')
        card = match.comparison_panel.cards[row.room_id][2]
        assert card.frame is not None and card.zoom_crop and card._source_rect().getRect() == (8, 2, 16, 8)
        assert row.actual_position == 42. and match.canvas.frame is None
        match.comparison_panel.zoom.setChecked(False)
        match.comparison_panel.render(0., shifts)
        assert card._source_rect().size() == card.image.size()

        row.paused = True
        dialog = open_region()
        canvas = dialog.findChild(Canvas)
        assert canvas.crop == QRectF(*row.crop)
        canvas.crop = QRectF(.1, .2, .3, .4)
        dialog.reject()
        assert row.crop == (.25, .125, .5, .5)
        dialog = open_region()
        canvas = dialog.findChild(Canvas)
        canvas.crop = QRectF(.1, .2, .3, .4)
        dialog.accept()
        match.comparison_panel.render(0., shifts)
        assert card.crop == canvas.crop == QRectF(*row.crop) and not card.waiting

        # A changing source rejects its editor and abandons both the frozen
        # preview and any in-flight alignment measurement.
        to_cancel = open_region()
        match.native_picture.epoch += 1
        adapter.render()
        assert row.region_editor is None and not to_cancel.isVisible() and card.frame is None
        match.compare.setChecked(False)
        row.paused = False
        adapter.alignment = Mock()
        adapter.alignment.wants_frame.side_effect = [True, False, True, False]
        player.playback_timing.side_effect = [(4., None), (4.02, None), (5., None)]
        future = Future()
        player.request_video_frame.return_value = future
        start_capture()
        future.set_result(image)
        start_capture()
        source, low, high, origin, sample = adapter.alignment.push_frame.call_args.args
        assert source == (row, player, match.native_picture.epoch) and (low, high, origin) == (4., 4.02, 100.)
        assert sample.width() == 32
        late = Future()
        player.request_video_frame.return_value = late
        start_capture()
        match.native_picture.epoch += 1
        late.set_result(image)
        start_capture()
        assert adapter.capture_ticket is None and adapter.alignment.push_frame.call_count == 1
    finally:
        adapter.close()
        match.close()
        app.processEvents()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', type=Path, required=True)
    parser.add_argument('--match-archive', type=Path, required=True)
    args = parser.parse_args()
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    sys.path[:0] = [str(args.host.resolve()), str(Path(__file__).resolve().parents[1] / 'plugins')]
    with TemporaryDirectory() as directory:
        with ZipFile(args.match_archive) as archive:
            archive.extractall(directory, members=[n for n in archive.namelist() if n.endswith('.py')])
        sys.path.insert(0, directory)
        check()
    print('IPTV comparison region, store editor, zoom and stale capture checks passed.')
