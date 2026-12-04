"""Verify matching history follows the workspace across row creation and reconnects."""
import argparse
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', required=True, type=Path)
    args = parser.parse_args()
    sys.path[:0] = [str(args.host.resolve()), str(Path(__file__).resolve().parents[1])]
    os.environ.update(QT_QPA_PLATFORM='offscreen', DDM_NO_SAVE='1')
    from PySide6.QtWidgets import QApplication, QWidget
    from ddm import config, plugins
    from plugins.match_sync.engine import Sample
    from plugins.match_sync.media import Decoder
    from plugins.match_sync.viewer import Viewer

    app = QApplication([])
    with TemporaryDirectory() as directory:
        config.DATA_ROOT = directory
        host = QWidget()
        host.settings, host.rooms = {}, []
        manager = plugins.PluginManager(window=host, plugins_dir=directory)
        context = plugins.PluginContext(manager, 'history_test')
        for search, expected in ((None, 60), (300, 330)):
            viewer = Viewer(context, {})
            if search is not None:
                viewer.alignment_search_seconds = search
            try:
                with patch.object(Decoder, 'start'), patch.object(viewer, '_start_chat'):
                    viewer.add_room('10088')
                    row = viewer.rows['10088']
                    viewer._start_row(row)
                decoder = row.decoder
                assert decoder.region_frames is None
                assert decoder.history.analysis_seconds == expected
                decoder.set_decorated_alignment(True)
                assert decoder.region_frames.maxlen == expected * 10
                decoder.history.set_origin(0.)
                for stamp in range(401):
                    decoder.history.append(stamp, stamp, Sample(stamp, 0, 0.))
                stamps = [entry.time for entry in decoder.history.snapshots()]
                assert stamps == list(range(400 - expected, 401))
                decoder._reconnect_history()
                assert decoder.history.analysis_seconds == expected and not decoder.history.samples
                decoder.set_decorated_alignment(False)
                assert decoder.region_frames is None
            finally:
                viewer.close()
                app.processEvents()
    print('PASS ordinary and extended matching history, bounded region thumbnails, reconnect')


if __name__ == '__main__':
    main()
