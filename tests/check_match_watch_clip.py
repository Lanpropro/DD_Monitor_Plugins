"""Offline shared-clip checks with cached H.264 video and a live Qt event loop."""
import argparse
from fractions import Fraction
import os
from pathlib import Path
import socket
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import Mock, patch


def make_history(path, origin):
    import av
    import numpy as np
    from plugins.match_sync.video import VideoHistory

    with av.open(str(path), 'w') as output:
        stream = output.add_stream('libx264', rate=20)
        stream.width, stream.height, stream.pix_fmt = 320, 180, 'yuv420p'
        stream.options = {'preset': 'ultrafast', 'g': '20', 'bf': '2'}
        for index in range(240):
            rgb = np.zeros((180, 320, 3), dtype=np.uint8)
            rgb[:, :, int(index >= 100)] = 180
            rgb[:, index:index + 6] = 230
            frame = av.VideoFrame.from_ndarray(rgb, format='rgb24')
            frame.pts, frame.time_base = index, Fraction(1, 20)
            for packet in stream.encode(frame):
                output.mux(packet)
        for packet in stream.encode(None):
            output.mux(packet)
    history = VideoHistory(seconds=15)
    history.set_origin(origin)
    with av.open(str(path)) as source:
        video = source.streams.video[0]
        history.codec = (video.codec_context.name, video.codec_context.extradata)
        for packet in source.demux(video):
            if packet.size:
                history.append_packet(packet)
            for frame in packet.decode():
                pts = float(frame.pts * frame.time_base)
                history.append(origin + pts, pts)
    return history


def check(app, directory, screenshot):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QWidget
    from plugins.match_sync import watch_clip
    from plugins.match_sync.d3d11_picture import D3D11Picture
    from plugins.match_sync.quick_danmaku import WindowedDanmaku
    from plugins.match_sync.replay import ReplayTimeline
    from plugins.match_sync.replay_preview import DEFAULT_PREVIEW_RATIO, preview_geometry

    base = time.monotonic() - 12
    history = make_history(directory / 'test.mkv', base)
    timeline = ReplayTimeline()
    for i in range(60):
        timeline.observe(base + i * .2, base + i * .2 + 2, {'main': 0})
    timeline.delay, timeline.cursor = 8., base + 4
    video = QWidget()
    video.setAttribute(Qt.WA_DontShowOnScreen)
    video.resize(1280, 720)
    video.show()
    preview = QWidget(video)
    preview.hide()
    sources = {'main': history}
    viewer = SimpleNamespace(picture=SimpleNamespace(video=video), alignment=SimpleNamespace(reference='main'),
                             running=True, replay=timeline, replay_histories=lambda: sources, quick_danmaku=Mock(),
                             replay_bar=SimpleNamespace(preview=preview), replay_preview_ratio=DEFAULT_PREVIEW_RATIO,
                             seek_replay=Mock(), audio=Mock(), multi_recorder=Mock(), fullscreen_dialog=None)
    clip = viewer.watch_clip = watch_clip.WatchClip(viewer)
    viewer.quick_danmaku.watch_crop.assert_called_once_with(clip)
    now = base + 12

    def wait_image(channel):
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            app.processEvents()
            if not clip.image.isNull() and clip.image.pixelColor(20, 20).getRgb()[channel] > 150:
                return
            QTest.qWait(10)
        raise AssertionError('Missing shared clip image')

    try:
        with patch.object(watch_clip, 'monotonic', side_effect=lambda: now):
            assert not clip.play(base - 1, 'expired')
            assert not clip.play(base + 10.5, 'unavailable')
            assert clip.play(base + 4, '好友分享 · 比赛高光')
            assert clip.isVisible() and clip.timer.isActive()
            assert abs(clip.start - base - 1) < .001 and abs(clip.end - base - 11) < .001
            assert clip.geometry() == preview_geometry(1280, 720, DEFAULT_PREVIEW_RATIO)
            wait_image(0)
            if screenshot:
                assert clip.grab().save(str(screenshot))
            # Keep the native surface from covering the child and mask the scrolling comments.
            assert clip in list(WindowedDanmaku.occluders(SimpleNamespace(viewer=viewer, layer=Mock())))
            canvas = Mock(zoom_crop=False)
            native = SimpleNamespace(viewer=viewer, requested=True, canvas=canvas, suspend=Mock())
            timeline.delay = 0.
            D3D11Picture.render(native, 'decoder', 1., 1.)
            native.suspend.assert_called_once()
            canvas.show_at.assert_called_once_with('decoder', 1.)
            timeline.delay = 8.
            preview.show()
            assert clip.y() == 8
            preview.hide()
            video.resize(960, 540)
            assert clip.geometry() == preview_geometry(960, 540, DEFAULT_PREVIEW_RATIO)
            now += 5
            wait_image(1)
            assert clip.reader.decoded > 1
            first = clip.reader
            assert clip.play(base + 7, '精彩片段')
            assert first.cancelled.is_set() and not first.thread.is_alive()
            second = clip.reader
            wait_image(0)
            QTest.mouseClick(clip.dismiss, Qt.LeftButton)
            assert not clip.timer.isActive() and clip.isHidden() and not second.thread.is_alive()
            assert clip.play(base + 7, '精彩片段')
            wait_image(0)
            now += 11
            QTest.qWait(80)
            assert clip.isHidden() and clip.reader is None
            assert clip.play(base + 4, '精彩片段')
            sources.clear()
            clip.advance()
            assert clip.isHidden() and not clip.timer.isActive()
            sources['main'] = history
            assert clip.play(base + 4, '精彩片段')
            video.hide()
            assert clip.isHidden() and clip.reader is None
            now += timeline.seconds
            assert not clip.play(base + 4, '过期')
            assert (timeline.delay, timeline.cursor) == (8., base + 4)
            viewer.seek_replay.assert_not_called()
            assert not viewer.audio.mock_calls and not viewer.multi_recorder.mock_calls
    finally:
        clip.close()
        video.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', type=Path, required=True)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(args.host.resolve())]
    os.environ['DDM_NO_SAVE'] = '1'
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtWidgets import QApplication
    from ddm import theme
    app = QApplication([])
    theme.apply('dark')
    with tempfile.TemporaryDirectory() as temp, patch.object(socket.socket, 'connect', side_effect=AssertionError):
        check(app, Path(temp), args.output)
    app.shutdown()
    print('PASS: silent cached H.264 clip, replay cursor unchanged, native overlay guards, expiry and cleanup')
