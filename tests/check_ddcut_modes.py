"""Real local capture: exclusive modes, archive identity, artwork and original files."""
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
from unittest.mock import patch

parser = argparse.ArgumentParser()
parser.add_argument('--host', type=Path, required=True)
args = parser.parse_args()
sys.path.insert(0, str(args.host.resolve()))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ['DDM_NO_SAVE'] = '1'
from PySide6.QtWidgets import QApplication, QMainWindow
from ddm import config, images
from ddm.plugins import PluginContext, PluginManager
from ddm.recording import RecordingManager, RecordingSession, input_args

root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('ddcut_modes', root / 'plugins/DDCut_Replay/plugin.py')
plugin_module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = plugin_module
spec.loader.exec_module(plugin_module)
media = sys.modules[spec.name + '.media']
ui = sys.modules[spec.name + '.workspace']
app = QApplication.instance() or QApplication([])
ffmpeg = shutil.which('ffmpeg')


def until(predicate, timeout=15):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if predicate():
            return
        time.sleep(.03)
    raise AssertionError('Local recording did not complete')


with tempfile.TemporaryDirectory(prefix='ddcut-modes-') as directory:
    data = Path(directory)
    source = data / 'source.mp4'
    subprocess.run([ffmpeg, '-y', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi',
        '-i', 'testsrc2=size=320x180:rate=30', '-t', '20', '-c:v', 'libx264',
        '-threads', '1', '-g', '30', str(source)], check=True, creationflags=subprocess.CREATE_NO_WINDOW)
    cover = data / 'cover.png'
    subprocess.run([ffmpeg, '-y', '-hide_banner', '-loglevel', 'error', '-i', str(source),
        '-frames:v', '1', str(cover)], check=True, creationflags=subprocess.CREATE_NO_WINDOW)

    class Tile:
        room = {'platform': 'bilibili', 'room_id': '123456', 'uname': '本地主播', 'title': '本地直播标题', 'live': True}
        stream_url, stream_headers, stream_codec = str(source), {}, 'avc'

        def isVisible(self):
            return True

    tile = Tile()
    host = QMainWindow()
    host.settings = {'recording_dir': str(data / 'recordings'), 'recording_format': 'mp4',
                     'recording_codec': 'copy', 'recording_replay_enabled': True, 'recording_min_free_mb': 256}
    host.wall = SimpleNamespace(tiles=[tile])
    host.capture_control = SimpleNamespace()
    host.recorder = RecordingManager(host.settings)
    manager = PluginManager(plugins_dir=str(data / 'plugins'), enabled=[])
    manager.window = host
    notices = []
    host.recorder.noticeWithRoom.connect(lambda message, room: notices.append(message))
    with patch.object(config, 'data_root', return_value=str(data)), patch.object(images, 'REPO', str(data)), \
         patch('ddm.recording.input_args', side_effect=lambda url, headers: ['-re', *input_args(url, headers)]):
        for path in (Path(images.room_cover_path('123456')), Path(images.room_avatar_path('123456'))):
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(cover, path)
        plugin = plugin_module.DDCutReplay()
        plugin.on_load(PluginContext(manager, 'ddcut_replay'))
        try:
            assert plugin.capture_mode == 'original' and host.recorder.supports_replay
            plugin.set_recording_settings_takeover(True)
            plugin.set_capture_mode('clip')
            assert not host.recorder.supports_replay
            assert not host.recorder.start(tile, recording=False)
            assert host.recorder.start(tile, recording=True)
            session = host.recorder.sessions[tile]
            until(lambda: session.review_info() is not None)
            try:
                plugin.set_capture_mode('original')
            except RuntimeError:
                pass
            else:
                raise AssertionError('Mode changed during recording')
            assert not host.recorder.save_replay(tile)
            plugin.set_recording_settings_takeover(False)
            assert plugin.capture_mode == 'original'
            assert plugin.hub.preferences['capture_mode'] == 'clip'
            assert host.recorder.sessions[tile] is session and not session.stopping
            row, = plugin.service.sources()
            assert row['active_recording_mode'] == 'clip'
            info = session.review_info()
            assert all(value in Path(info['path']).name for value in ('哔哩哔哩', '本地主播', '本地直播标题', '123456'))
            assert Path(info['cover_path']).is_file() and Path(info['avatar_path']).is_file()
            host.recorder.stop(tile)
            until(lambda: tile not in host.recorder.sessions)
            assert not list((data / 'recordings/replays').glob('*'))
            assert not list((data / 'recordings').glob('*.mp4'))
            assert any(message.startswith('已保存切片素材：') for message in notices)
            assert not any('已保存即时回放' in message for message in notices)
            saved = json.loads(Path(info['path']).with_name('recording.json').read_text(encoding='utf-8'))
            assert saved['complete'] and saved['ended_at'] >= saved['created_at']
            assert '#EXT-X-ENDLIST' in Path(saved['path']).read_text(encoding='utf-8')

            tile.room.pop('platform')  # Bilibili rooms also arrive as numeric IDs without a platform field.
            assert host.recorder.session_factory is RecordingSession and host.recorder.supports_replay
            assert host.recorder.start(tile, recording=True)
            assert type(host.recorder.sessions[tile]) is RecordingSession
            row, = plugin.service.sources()
            assert row['active_recording_mode'] == 'normal'
            time.sleep(2.5)
            host.recorder.stop(tile)
            until(lambda: tile not in host.recorder.sessions and not host.recorder.exports)
            originals = list((data / 'recordings').glob('*.mp4'))
            replays = list((data / 'recordings/replays').glob('*.mp4'))
            assert len(originals) == len(replays) == 1
            for output in originals + replays:
                assert all(value in output.name for value in ('本地主播', 'bilibili', '本地直播标题', '123456'))
                assert media.probe(media.Job('probe', 'test'), ffmpeg, output, data / 'work')['duration'] > 1
                metadata = json.loads(output.with_suffix(output.suffix + '.recording.json').read_text(encoding='utf-8'))
                assert metadata['room']['title'] == '本地直播标题' and Path(metadata['cover_path']).is_file()
            entries = media.scan_directory(media.Job('scan', 'scan'), data / 'recordings')
            assert len(entries) == 3 and all(entry['room']['uname'] == '本地主播' for entry in entries)
            view = ui.Workspace(plugin)
            plugin.workspace = view
            plugin.hub.entries = entries
            assert view.category.value() == 'archive'
            view.refresh_library()
            assert view.library.count() == 3
            card = view.library.itemWidget(view.library.item(0))
            assert card.image.pixmap() is not None and not card.image.pixmap().isNull()
            with patch.object(ui.Preview, 'load'):
                view.review({**entries[0], **media.probe(media.Job('probe', 'test'), ffmpeg, entries[0]['path'], data / 'work')})
                assert view.tabs.count() == 1 and not view.review_panel.isHidden()
                assert view.review_page is view.library_page
            # Both outputs share one FFmpeg input; native encoding stays independent.
            clip_folder = data / 'independent-clips'
            plugin.set_clip_options(dict(directory=str(clip_folder), segment_seconds=1, danmaku=True))
            plugin.set_recording_settings_takeover(True)
            assert plugin.capture_mode == 'clip'
            plugin.set_capture_mode('both')
            host.settings.update(recording_codec='h264', recording_encoder='cpu', recording_fps=12)
            before_originals = set((data / 'recordings').glob('*.mp4'))
            before_replays = set((data / 'recordings/replays').glob('*.mp4'))
            assert host.recorder.start(tile, recording=False)
            dual = host.recorder.sessions[tile]
            until(lambda: dual.process is not None)
            assert dual.review_info() is None  # Pure native cache does not write a clip archive.
            assert host.recorder.start(tile, recording=True)
            until(lambda: dual.review_info() is not None)
            assert dual.clip.process is dual.process
            assert dual.settings['recording_codec'] == 'h264'
            assert dual.clip.settings['recording_codec'] == 'copy'
            assert dual.clip.segment_seconds == 1
            plugin.on_event(plugin_module.api.EVENT_DANMAKU, {'room_id': '123456', 'message': {'text': 'dual chat'}})
            dual.update_review()
            dual_info = dual.review_info()
            assert Path(dual_info['path']).is_relative_to(clip_folder)
            snapshot = plugin.service.snapshot(str(id(tile)), dual.session_id)
            assert snapshot['index_format'] == 'hls'
            assert all(Path(path).is_relative_to(clip_folder) for path in snapshot['parts'])
            plugin.service.release(snapshot['lease'])
            # A source refresh keeps both output families and chat/archive metadata.
            refreshed = data / 'refreshed.mp4'
            shutil.copy2(source, refreshed)
            chunk = dual.chunk
            tile.stream_url = str(refreshed)
            host.recorder.on_resolved(tile)
            until(lambda: dual.chunk > chunk and dual.review_info() and len(dual.clip._lists) > 1)
            # Native auto-rotation also closes the companion archive and starts another.
            dual.output_started_at = time.monotonic() - 3700
            chunk = dual.chunk
            until(lambda: dual.chunk > chunk and dual.review_info() and dual.clip._saved is False)
            host.recorder.stop(tile)
            until(lambda: tile not in host.recorder.sessions and not host.recorder.exports)
            native_files = set((data / 'recordings').glob('*.mp4')) - before_originals
            replay_files = set((data / 'recordings/replays').glob('*.mp4')) - before_replays
            assert len(native_files) >= 2 and replay_files
            archives = list(clip_folder.rglob('recording.json'))
            assert len(archives) >= 2
            for path in archives:
                item = json.loads(path.read_text(encoding='utf-8'))
                assert item['complete'] and '#EXT-X-ENDLIST' in Path(item['path']).read_text(encoding='utf-8')
                assert media.probe(media.Job('probe', 'dual'), ffmpeg, item['path'], data/'work')['duration'] > 0
            assert 'dual chat' in Path(dual_info['danmaku_path']).read_text(encoding='utf-8')
            ffprobe = shutil.which('ffprobe')
            def fps(path):
                result = json.loads(subprocess.check_output([ffprobe, '-v', 'error', '-select_streams', 'v:0',
                    '-show_entries', 'stream=avg_frame_rate', '-of', 'json', str(path)]))
                numerator, denominator = map(int, result['streams'][0]['avg_frame_rate'].split('/'))
                return numerator/denominator
            assert abs(fps(next(iter(native_files))) - 12) < .1
            assert abs(fps(dual_info['path']) - 30) < .1
            # A companion-index failure must not prevent a native file from being saved.
            before_originals = set((data/'recordings').glob('*.mp4'))
            assert host.recorder.start(tile, recording=True)
            failed = host.recorder.sessions[tile]
            until(lambda: failed.review_info() is not None)
            with patch.object(failed.clip, 'save_recording', side_effect=OSError('fixture index failure')):
                host.recorder.stop(tile)
                until(lambda: tile not in host.recorder.sessions and not host.recorder.exports)
            assert set((data/'recordings').glob('*.mp4')) - before_originals
            assert any('切片素材保存失败' in text for text in notices)
            assert failed.clip.finished_parts()
            # HLS can finish even when there are no usable native parts to merge.
            assert host.recorder.start(tile, recording=True)
            missing_primary = host.recorder.sessions[tile]
            until(lambda: missing_primary.review_info() is not None)
            orphan_info = missing_primary.review_info()
            with patch.object(missing_primary, 'finished_parts', return_value=[]):
                host.recorder.stop(tile)
                until(lambda: tile not in host.recorder.sessions and not host.recorder.exports)
            assert json.loads(Path(orphan_info['path']).with_name('recording.json').read_text(encoding='utf-8'))['complete']
            # On exit both native and HLS outputs are finalized; automatic replay is not saved.
            assert host.recorder.start(tile, recording=True)
            exiting = host.recorder.sessions[tile]
            until(lambda: exiting.review_info() is not None)
            final_info = exiting.review_info()
            host.recorder.shutdown()
            assert json.loads(Path(final_info['path']).with_name('recording.json').read_text(encoding='utf-8'))['complete']
            assert not host.recorder.sessions
            host.recorder.timer.start()
            plugin.set_recording_settings_takeover(False)
            plugin.on_unload()
            plugin = plugin_module.DDCutReplay()
            plugin.on_load(PluginContext(manager, 'ddcut_replay'))
            assert plugin.capture_mode == 'original' and host.recorder.session_factory is RecordingSession
            assert plugin.hub.preferences['capture_mode'] == 'both'
        finally:
            plugin.on_unload()
            host.recorder.shutdown()
            host.close()
print('PASS: three recording modes, dual native encode + HLS copy, chat, refresh, rotation, buffer promotion, partial failure, shutdown, original video + replay, clip-only archive, readable names/notifications, metadata/artwork, inline review and mode persistence')
