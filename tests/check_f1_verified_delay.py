"""Exercise the real spinbox, lock snapshot, room preferences and reference changes."""
import argparse
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from zipfile import ZipFile


def check(folder):
    from PySide6.QtWidgets import QApplication, QWidget
    from ddm import config, plugins
    from match_sync import alignment_control, presentation
    from match_sync.viewer import Viewer
    from f1_play.match_presentation import MatchPresentation, allow_verified_offset
    app=QApplication([])
    config.DATA_ROOT=folder
    host=QWidget()
    host.settings, host.rooms={}, []
    manager=plugins.PluginManager(window=host, plugins_dir=folder)
    context=plugins.PluginContext(manager, 'verified_delay_test')
    main, peer='10088', '10089'
    viewer=Viewer(context,{})
    try:
        viewer.add_room(main)
        viewer.add_room(peer)
        owner=SimpleNamespace(match=viewer)
        MatchPresentation.update_offset_limits(owner, restore_saved=True)
        row=viewer.rows[peer]
        assert row.delay.minimum()==-60 and row.delay.maximum()==300
        allow_verified_offset(row, main, -76.32)
        shifts={main:-85., peer:-8.68}
        viewer.alignment.automatic=True
        presentation._sync_delay_controls(viewer, shifts)
        assert row.delay.value()==-76.32
        alignment_control._save_delay_offsets(viewer, shifts)
        # Only a floating-point rounding residual remains in memory after locking.
        assert abs(viewer.alignment.lags[peer]) < .00001
        viewer.save()
        saved=next(p for p in context.setting('rooms') if p['room_id']==peer)
        assert saved['verified_delay_bound']==[main,-76.32] and saved['delay']==-76.32
    finally:
        viewer.close()
    for marked, reference, expected in [(True,main,-76.32),(False,main,-60.),(True,'10090',-60.)]:
        viewer=Viewer(context,{})
        try:
            viewer.automatic.setChecked(False)
            viewer.add_room(reference)
            options=dict(saved, verified_delay_bound=saved['verified_delay_bound'] if marked else None)
            viewer.add_room(peer, options)
            owner=SimpleNamespace(match=viewer)
            MatchPresentation.update_offset_limits(owner, restore_saved=True)
            assert viewer.rows[peer].delay.value()==expected
            viewer.main.setCurrentIndex(viewer.main.findData(peer))
            MatchPresentation.update_offset_limits(owner)
            assert viewer.rows[peer].delay.minimum()==-60
            assert viewer.rows[peer].verified_delay_bound is None
        finally:
            viewer.close()
            app.processEvents()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', required=True, type=Path)
    parser.add_argument('--match-archive', required=True, type=Path)
    args=parser.parse_args()
    os.environ.update(QT_QPA_PLATFORM='offscreen',DDM_NO_SAVE='1')
    sys.path[:0]=[str(args.host.resolve()),str(Path(__file__).resolve().parents[1]/'plugins')]
    with TemporaryDirectory() as folder:
        with ZipFile(args.match_archive) as archive:
            archive.extractall(folder,members=[n for n in archive.namelist() if n.endswith('.py')])
        sys.path.insert(0,folder)
        check(folder)
    print('PASS: verified ordinary offset display, persistence, reference change and manual defaults')
