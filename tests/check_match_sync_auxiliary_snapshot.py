"""Exercise split presentation across a source or alignment change."""
import argparse
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--host', type=Path, required=True)
    args = parser.parse_args()
    sys.path[:0] = [str(args.host), str(Path(__file__).resolve().parents[1])]
    os.environ.update(QT_QPA_PLATFORM='offscreen', DDM_NO_SAVE='1', DDM_MATCH_DIAGNOSTICS='0')
    from PySide6.QtWidgets import QApplication, QWidget
    from ddm import plugins
    from plugins.match_sync.viewer import Viewer

    app = QApplication([])
    host = QWidget()
    host.settings, host.rooms = {}, []
    with tempfile.TemporaryDirectory() as directory:
        manager = plugins.PluginManager(window=host, plugins_dir=directory)
        viewer = Viewer(plugins.PluginContext(manager, 'test_snapshot'), {})
        viewer.add_room('1')
        viewer.running = True
        try:
            with patch.object(viewer, '_start_row'), patch.object(viewer, '_render_overlay') as overlay:
                viewer._picture_tick()
                viewer.rendered_shifts.clear()  # Cleared on entering independent playback.
                viewer._auxiliary_tick()
                overlay.assert_not_called()
                viewer._picture_tick()
                viewer._auxiliary_tick()
                overlay.assert_called_once()
                viewer._picture_tick()
                viewer.add_room('2')
                viewer._auxiliary_tick()
                overlay.assert_called_once()
                viewer._picture_tick()
                viewer._auxiliary_tick()
                assert overlay.call_count == 2
                viewer.remove_room('2')
                viewer._auxiliary_tick()
                assert overlay.call_count == 2
                viewer._picture_tick()
                viewer._auxiliary_tick()
                assert overlay.call_count == 3
        finally:
            viewer.close()
            app.processEvents()
    print('Split presentation resumes after offset invalidation and room changes')


if __name__ == '__main__':
    main()
