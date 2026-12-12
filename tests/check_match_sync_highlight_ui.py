"""Offline replay marker painting, hover, seeking and recording safeguards."""
import argparse
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch


def check(app, output):
    from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QToolTip, QWidget
    from plugins.match_sync import replay
    from plugins.match_sync.highlights import Highlight
    from plugins.match_sync.chat_control import live_chat_events, replay_chat_events
    from collections import deque

    # Backlogged chat remains in replay history. Only fresh arrivals contribute
    # to detection, even while the viewer is watching an earlier play.
    history = replay.ReplayTimeline()
    history.highlights = Mock()
    history.delay = 5
    history.cursor = 94
    sink = SimpleNamespace(replay=history, overlay_pending={})
    row = SimpleNamespace(pending=deque([1, 2]), label=lambda: 'room', color='#fff')
    batch = [(91, 'A', row, 91, {'text': 'late'}), (95, 'A', row, 95, {'text': 'now'})]
    assert not list(live_chat_events(sink, batch, 95, 100, 0))
    history.highlights.chat.assert_called_once_with(100, 'A', {'text': 'now'})
    assert len(list(replay_chat_events(sink, 101, {'A': 0}))) == 2
    assert history.highlights.chat.call_count == 1

    picture = QWidget()
    picture.setAttribute(Qt.WA_DontShowOnScreen)
    picture.resize(1280, 720)
    picture.video = QWidget(picture)
    picture.bottom = QWidget(picture)
    picture.status_label = QWidget(picture.bottom)
    picture.bottom.setGeometry(0, 672, 1280, 48)
    picture.status_label.resize(1280, 48)
    picture.status_label.setStyleSheet('background: #14171e; color: white')
    timeline = replay.ReplayTimeline()
    history = SimpleNamespace(origin=100, bounds_at=lambda stamp: (100, 200),
                              audio=SimpleNamespace(end=101 * replay.RATE, capacity=101 * replay.RATE))
    histories = {'main': history}
    for stamp in range(100, 201):
        timeline.observe(stamp, stamp, {'main': 0})
    viewer = SimpleNamespace(picture=picture, replay=timeline, replay_histories=lambda: histories,
                             rows=histories, running=True, return_live=Mock(), seek_replay=Mock(),
                             multi_recorder=None, replay_preview_ratio=.2)
    match = Highlight(150, 'match', 89, 3, 2, 4.2)
    reaction = Highlight(150, 'reaction', 71, 1, 1, 0)
    single = Highlight(125, 'kill', 0, 0, 0, 0, kills=1)
    multiple = Highlight(150, 'kill', 0, 0, 0, 0, kills=3)
    close = Highlight(154, 'kill', 0, 0, 0, 0, kills=1)
    timeline.highlights.markers.extend([Highlight(99, 'match', 80, 1, 1, 0), single, multiple, match, reaction, close])
    with patch.object(replay, 'time', monotonic=lambda: 200), patch.object(QToolTip, 'showText') as tooltip:
        bar = replay.ReplayBar(viewer)
        slider = bar.slider
        picture.show()
        app.processEvents()
        bar.refresh(force=True)
        app.processEvents()
        assert slider.isEnabled() and slider.width() > 200
        assert [marker for x, marker in slider.marker_points()] == [single, multiple, match, reaction, close]

        def move(pos, button=Qt.NoButton):
            app.sendEvent(slider, QMouseEvent(QEvent.MouseMove, QPointF(pos), QPointF(slider.mapToGlobal(pos)),
                                               Qt.NoButton, button, Qt.NoModifier))

        for width in (1280, 260):
            picture.status_label.resize(width, 48)
            bar.refresh(force=True)
            app.processEvents()
            points = {marker: x for x, marker in slider.marker_points()}
            x = points[multiple]
            top, middle, bottom = QPoint(x, 3), QPoint(x, 6), QPoint(x, 9)
            assert slider.marker_at(top) == match and slider.marker_at(bottom) == reaction
            assert slider.marker_at(middle) == multiple
            assert slider.marker_at(QPoint(points[close], 6)) == close
            image = slider.grab()
            scale = image.devicePixelRatio()
            pixels = image.toImage()
            assert pixels.pixelColor(round(x * scale), round(2 * scale)).red() > 210
            pink = pixels.pixelColor(round(x * scale), round(5 * scale))
            assert pink.red() > 210 and pink.blue() > 110 and pink.green() < 150
            assert pixels.pixelColor(round(x * scale), round(9 * scale)).green() > 180
            if output:
                output.mkdir(parents=True, exist_ok=True)
                assert picture.status_label.grab().save(str(output / f'highlights-{width}.png'))

        with patch.object(bar.preview, 'show_target') as preview, patch.object(bar.preview, 'dismiss') as dismiss:
            move(bottom)
            assert preview.call_args.args[0] == 150 and '主播反应' in tooltip.call_args.args[1]
            move(top)
            assert '比赛高光' in tooltip.call_args.args[1] and '4.2 倍' in tooltip.call_args.args[1]
            move(QPoint(points[single], 6))
            assert preview.call_args.args[0] == 125 and tooltip.call_args.args[1].splitlines()[0] == '击杀候选'
            move(middle)
            assert preview.call_args.args[0] == 150
            assert tooltip.call_args.args[1].splitlines() == ['连续击杀候选 · 3 次', '点击提前最多 8 秒回看']
            move(QPoint(4, 3))
            assert bar.hover_marker is None and dismiss.called and preview.call_count == 4
            viewer.seek_replay.assert_not_called()
            QTest.mouseClick(slider, Qt.LeftButton, pos=top)
            viewer.seek_replay.assert_called_once_with(142)
            viewer.seek_replay.reset_mock()
            QTest.mouseClick(slider, Qt.LeftButton, pos=QPoint(points[single], 6))
            viewer.seek_replay.assert_called_once_with(117)
            viewer.seek_replay.reset_mock()
            viewer.multi_recorder = object()
            QTest.mouseClick(slider, Qt.LeftButton, pos=middle)
            assert '录制中' in tooltip.call_args.args[1]
            viewer.seek_replay.assert_not_called()
            timeline.highlights.markers[:] = [match]
            bar.refresh(force=True)
            assert slider.marker_at(bottom) == match
            QTest.mouseClick(slider, Qt.LeftButton, pos=bottom)
            assert '录制中' in tooltip.call_args.args[1]
            viewer.seek_replay.assert_not_called()
            viewer.return_live.assert_not_called()
            viewer.multi_recorder = None
            QTest.mousePress(slider, Qt.LeftButton, pos=top)
            target = QPoint(x + 10, 3)
            move(target, Qt.LeftButton)
            QTest.mouseRelease(slider, Qt.LeftButton, pos=target)
            assert viewer.seek_replay.call_count == 1 and viewer.seek_replay.call_args.args[0] > 150
            viewer.seek_replay.reset_mock()
            QTest.mousePress(slider, Qt.LeftButton, pos=top)
            history.bounds_at = lambda stamp: (155, 200)
            QTest.mouseRelease(slider, Qt.LeftButton, pos=top)
            viewer.seek_replay.assert_not_called()
            assert not slider.markers
        picture.close()
        bar.preview.stop()
        picture.deleteLater()
        app.sendPostedEvents(None, QEvent.DeferredDelete)
    return dict(passed=True, narrow=True, simultaneous=True, kill_candidates=True, hover=True, preroll=8,
                recording_protected=True, expired_rejected=True, drag_preserved=True)


def main():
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
    print(json.dumps(check(app, args.output)))
    app.shutdown()


if __name__ == '__main__':
    main()
