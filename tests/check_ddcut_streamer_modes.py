"""Offline capture and review for per-streamer recording modes."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import Mock, patch

parser = argparse.ArgumentParser()
parser.add_argument('--host', type=Path, required=True)
args = parser.parse_args()
sys.path.insert(0, str(args.host.resolve()))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ['DDM_NO_SAVE'] = '1'
from PySide6.QtWidgets import QApplication, QMainWindow
from ddm import config
from ddm.plugins import PluginContext, PluginManager
from ddm.recording import RecordingManager, RecordingSession, input_args
from ddm.recording_session import BackgroundRecordingSource

root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('ddcut_streamer_modes', root / 'plugins/DDCut_Replay/plugin.py')
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)
Workspace = sys.modules[spec.name + '.workspace'].Workspace
app = QApplication.instance() or QApplication([])
ffmpeg = shutil.which('ffmpeg')


def wait_for(predicate):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(.04)
    raise AssertionError('Local recording did not complete')


with tempfile.TemporaryDirectory(prefix='ddcut-streamer-modes-') as directory:
    data = Path(directory)
    video = data / 'input.mp4'
    subprocess.run([ffmpeg, '-y', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=12',
                    '-t', '6', '-c:v', 'libx264', '-threads', '1', '-g', '12', str(video)],
                   check=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    host = QMainWindow()
    original_dir, clip_dir = data / 'originals', data / 'clips'
    host.settings = {'recording_dir': str(original_dir), 'recording_format': 'mp4',
                     'recording_codec': 'copy', 'recording_min_free_mb': 256}
    host.wall = SimpleNamespace(tiles=[])
    host.capture_control = SimpleNamespace()
    recorder = host.recorder = RecordingManager(host.settings)
    recorder.source_resolver = lambda session: recorder.source_resolved(session, str(video), {}, 'avc')
    manager = PluginManager(plugins_dir=str(data / 'plugins'), enabled=[])
    manager.window = host
    plugin = module.DDCutReplay()
    with patch.object(config, 'data_root', return_value=str(data)), \
         patch('ddm.recording.input_args', side_effect=lambda url, headers: ['-re', *input_args(url, headers)]):
        plugin.on_load(PluginContext(manager, 'ddcut_replay'))
        try:
            assert plugin.capture_mode == 'original'
            old_clip = recorder.background_clip_factory
            assert old_clip is plugin.backends[0]
            plugin.set_clip_options(dict(directory=str(clip_dir), segment_seconds=1, danmaku=False))
            assert recorder.background_clip_factory is plugin.backends[0] is not old_clip
            plugin.set_recording_settings_takeover(True)
            plugin.set_capture_mode('both')
            clip = BackgroundRecordingSource({'room_id': '1001', 'uname': 'Clip'}, None, recording_mode='clip')
            native = BackgroundRecordingSource({'room_id': '1002', 'uname': 'Native'}, None, recording_mode='normal')
            assert recorder.start_background(clip) and recorder.start_background(native)
            assert type(recorder.sessions[clip]) is plugin.backends[0]
            assert type(recorder.sessions[native]) is RecordingSession
            assert recorder.session_factory is plugin.backends[1]
            wait_for(lambda: recorder.sessions[clip].review_info() is not None)
            entry, = [row for row in plugin.service.sources() if row.get('recording_mode') == 'clip']
            view = SimpleNamespace(source=lambda: entry, owner=SimpleNamespace(capture_mode='original'),
                                   service=plugin.service, open_recording=Mock(), cancel_pending_review=Mock())
            view._is_original_source = lambda row: Workspace._is_original_source(view, row)
            Workspace.prepare_review(view, entry)
            view.open_recording.assert_called_once_with(entry)
            assert entry['active_recording_mode'] == 'clip'
            assert view._is_original_source({**entry, 'active_recording_mode': 'normal'})
            archive = Path(recorder.sessions[clip].review_info()['path']).with_name('recording.json')
            recorder.stop(clip, confirmed_offline=True)
            recorder.stop(native, confirmed_offline=True)
            wait_for(lambda: not recorder.sessions and not recorder.exports)
            assert archive.is_relative_to(clip_dir) and json.loads(archive.read_text(encoding='utf-8'))['complete']
            assert len(list(original_dir.glob('*.mp4'))) == 1
            assert len(list(clip_dir.rglob('recording.json'))) == 1
        finally:
            recorder.shutdown()
            plugin.on_unload()
            host.close()
print('PASS: per-streamer original MP4 and DDCut archive, independent settings and live review')
