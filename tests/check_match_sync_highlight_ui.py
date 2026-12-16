"""Offline replay marker painting, hover, seeking and recording safeguards."""
import argparse
from dataclasses import replace
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch


def check(app, output):
    from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
    from PySide6.QtGui import QImage, QMouseEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QToolTip, QWidget
    from plugins.match_sync import replay, replay_preview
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
    history.frame_at = lambda stamp: (stamp, stamp - 100)
    history.segment_at = lambda stamp: None
    frame = QImage(240, 135, QImage.Format_RGB32)
    frame.fill(Qt.black)
    histories = {'main': history}
    for stamp in range(100, 201):
        timeline.observe(stamp, stamp, {'main': 0})
    viewer = SimpleNamespace(picture=picture, replay=timeline, replay_histories=lambda: histories,
                             rows={'main': SimpleNamespace(decoder=SimpleNamespace(history=history))},
                             alignment=SimpleNamespace(reference='main'), running=True,
                             return_live=Mock(), seek_replay=Mock(),
                             multi_recorder=None, replay_preview_ratio=.2)
    match = Highlight(150, 'match', 89, 3, 2, 4.2)
    reaction = Highlight(150, 'reaction', 71, 1, 1, 0)
    single = Highlight(125, 'kill', 0, 0, 0, 0, kills=1)
    multiple = Highlight(150, 'kill', 0, 0, 0, 0, kills=4)
    clutch = Highlight(150, 'clutch', 0, 0, 0, 0, opponents=3)
    lost = replace(clutch, outcome='lost')
    isolated = Highlight(175, 'clutch', 0, 0, 0, 0, opponents=4, outcome='won')
    close = Highlight(154, 'kill', 0, 0, 0, 0, kills=1)
    markers = [single, clutch, multiple, match, reaction, close, isolated]
    timeline.highlights.markers.extend([Highlight(99, 'match', 80, 1, 1, 0), *markers])
    with patch.object(replay, 'time', monotonic=lambda: 200), patch.object(QToolTip, 'showText') as tooltip:
        bar = replay.ReplayBar(viewer)
        slider = bar.slider
        picture.show()
        app.processEvents()
        bar.refresh(force=True)
        app.processEvents()
        assert slider.isEnabled() and slider.width() > 200
        assert [marker for x, marker in slider.marker_points()] == markers

        def move(pos, button=Qt.NoButton):
            app.sendEvent(slider, QMouseEvent(QEvent.MouseMove, QPointF(pos), QPointF(slider.mapToGlobal(pos)),
                                               Qt.NoButton, button, Qt.NoModifier))

        # Keep only the geometry and alpha masks. Retaining the paint-event
        # QPainter in call_args would outlive the native paint device.
        paint_name = replay_preview._paint_name

        def collect_names(painter, rect, player):
            drawn.append((rect, player))
            paint_name(painter, rect, player)

        for width in (1280, 260):
            picture.status_label.resize(width, 48)
            bar.refresh(force=True)
            app.processEvents()
            points = {marker: x for x, marker in slider.marker_points()}
            x = points[multiple]
            top, kill_pos, clutch_pos, bottom = (QPoint(x, y) for y in (2, 5, 8, 10))
            assert slider.marker_at(top) == match and slider.marker_at(bottom) == reaction
            assert slider.marker_at(kill_pos) == multiple and slider.marker_at(clutch_pos) == clutch
            assert slider.marker_at(QPoint(points[close], 5)) == close
            assert slider.marker_at(QPoint(points[isolated], 2)) == isolated
            image = slider.grab()
            scale = image.devicePixelRatio()
            pixels = image.toImage()
            # Sample the physical pixel containing the logical point. Rounding
            # can move a narrow triangle sample onto its neighbour's outline.
            column = int(x * scale)
            assert pixels.pixelColor(column, round(2 * scale)).red() > 210
            pink = pixels.pixelColor(column, round(5 * scale))
            assert pink.red() > 210 and pink.blue() > 110 and pink.green() < 150
            violet = pixels.pixelColor(column, round(8 * scale))
            assert violet.blue() > 215 and 150 < violet.red() < 220
            # Only y=10..11 is exposed under the clutch. At 125% the cyan
            # fill shares a pixel with the outline, so check its hue as well.
            cyan = pixels.pixelColor(column, int(10.5 * scale))
            assert cyan.green() > 160 and cyan.green() - cyan.red() > 75
            assert abs(cyan.green() - cyan.blue()) < 15
            # Settle the hovered clutch in place without a mouse move. Both
            # completed results must still share the original clutch lane.
            with patch.object(bar.preview, 'show_target') as show:
                move(clutch_pos)
                assert '胜负未确认' in tooltip.call_args.args[1]
                clutch_index = timeline.highlights.markers.index(clutch)
                timeline.highlights.markers[clutch_index] = lost
                bar.refresh(force=True)
                assert bar.hover_marker == lost
                assert show.call_args.args == (150, '残局 · 1v3 · 失败  00:50')
                assert tooltip.call_args.args[1].splitlines()[0] == '残局 · 1v3 · 失败'
                move(QPoint(points[isolated], 8))
                assert show.call_args.args == (175, '残局 · 1v4 · 获胜  01:15')
                assert '胜负未确认' not in tooltip.call_args.args[1]
                move(QPoint(4, 3))
            pixels = slider.grab().toImage()
            loss = pixels.pixelColor(round((x + 2) * scale), round(8 * scale))
            win = pixels.pixelColor(round((points[isolated] + 2) * scale), round(8 * scale))
            assert loss.red() > loss.blue() and win.green() > win.red()
            if output:
                output.mkdir(parents=True, exist_ok=True)
                assert picture.status_label.grab().save(str(output / f'highlights-{width}.png'))
            # The original clutch and the 1v1 can map to the same pixel.
            # Moving their artwork apart must not change either seek target.
            duel = replace(lost, stamp=150.01, opponents=1)
            left = replace(duel, stamp=125, outcome='left')
            right = replace(duel, stamp=175, outcome='right')
            timeline.highlights.markers[:] = [left, lost, multiple, match, reaction, duel, right]
            bar.refresh(force=True)
            pair = {marker: px for px, marker in slider.marker_points()}
            assert pair[duel] - pair[lost] >= 8 and pair[multiple] == x
            assert slider.marker_at(kill_pos) == multiple and slider.marker_at(bottom) == reaction
            with patch.object(bar.preview, 'show_target') as show:
                for marker, title in ((left, '1v1 · 左方获胜'), (right, '1v1 · 右方获胜'),
                                      (lost, '1v3 · 失败'), (duel, '1v1 · 失败')):
                    pos = QPoint(pair[marker], 8)
                    move(pos)
                    assert bar.hover_marker == marker and title in tooltip.call_args.args[1]
                    assert show.call_args.args[0] == marker.stamp
                    QTest.mouseClick(slider, Qt.LeftButton, pos=pos)
                    viewer.seek_replay.assert_called_once_with(marker.stamp - 8)
                    viewer.seek_replay.reset_mock()
                move(QPoint(4, 3))
            pixels = slider.grab().toImage()
            for marker, dx in ((left, -2), (right, 2)):
                winner = pixels.pixelColor(round((pair[marker] + dx) * scale), round(8 * scale))
                assert winner.green() > winner.red()
            if output:
                assert picture.status_label.grab().save(str(output / f'duels-{width}.png'))
            timeline.highlights.markers[:] = [replace(lost, stamp=199.98), replace(duel, stamp=199.99)]
            bar.refresh(force=True)
            first, second = slider.marker_points()
            assert first[0] + 8 <= second[0] <= slider.width() - 5
            timeline.highlights.markers[:] = markers
            bar.refresh(force=True)
            # The player's round total must never inflate the current group.
            double = replace(multiple, kills=2, kill_teams=2, credits=((6, 2, 4),))
            crossfire = replace(multiple, kill_teams=3, credits=((5, 2, 2), (10, 2, 3)))
            teammates = replace(multiple, kill_teams=1, credits=((1, 2, 3), (3, 2, 2)))
            cases = [
                (double, '同一人双杀', '右方 1 号位 · 本组 2 次（双杀） · 本回合累计 4 次'),
                (crossfire, '双方交火 · 含双杀', '右方 5 号位 · 本组 2 次（双杀） · 本回合累计 3 次'),
                (teammates, '同队两人各双杀', '左方 3 号位 · 本组 2 次（双杀） · 本回合累计 2 次'),
                (replace(multiple, kill_teams=3), '双方交火 · 4 次', ''),
                (replace(multiple, kills=3, kill_teams=1, credits=((1, 2, 2), (3, 1, 1))),
                 '多人击杀 · 含双杀', '本组合计 3 次击杀'),
                (replace(multiple, credits=((1, 1, 2),)), '击杀 · 4 次', '本组另有 3 次未确认选手'),
                (replace(multiple, kills=1, credits=((2, 1, 2),)), '击杀 · 1 次', '本组 1 次 · 本回合累计 2 次'),
            ]
            for count, title in ((3, '同一人三杀'), (4, '同一人四杀'), (5, '同一人五杀')):
                cases.append((replace(multiple, kills=count, credits=((2, count, count),)), title, '左方 2 号位'))
            with patch.object(bar.preview, 'show_target') as show:
                move(kill_pos)
                for marker, title, detail in cases:
                    timeline.highlights.markers[:] = [lost, marker, match, reaction]
                    bar.refresh(force=True)
                    assert bar.hover_marker == marker
                    assert show.call_args.args == (150, f'{title}  00:50')
                    hint = tooltip.call_args.args[1]
                    assert hint.splitlines()[0] == title and detail in hint
                    if marker in (crossfire, teammates):
                        assert hint.count('本组 2 次（双杀）') == 2 and '四杀' not in hint
                        assert '本组合计 4 次击杀' in hint
                move(QPoint(4, 3))
            timeline.highlights.markers[:] = markers
            bar.refresh(force=True)

            # Render the actual preview, including a tight, unaligned alpha
            # mask, late player details, missing positions and drag cleanup.
            picture.video.resize(width, 720 if width > 260 else 180)
            viewer.replay_preview_ratio = .1
            preview_card = bar.preview
            mask = (2, 67, 19, bytes([255]) * (67 * 19))
            feed = replace(multiple, credits=((1, 1, 2), (2, 2, 2)), players=(mask,))
            timeline.highlights.markers[:] = [feed]
            bar.refresh(force=True)
            with patch.object(preview_card.frames, 'get', return_value=(150, frame)):
                move(kill_pos)
                assert preview_card.marker == feed and '多人击杀' in preview_card.caption
                assert '本组另有 1 次未确认选手' in tooltip.call_args.args[1]
                assert picture.video.rect().contains(preview_card.geometry())
                drawn = []
                with patch.object(replay_preview, '_paint_name', collect_names):
                    image = preview_card.grab()
                    assert [player for _, player in drawn] == [mask, (1, 0, 0, b'')]
                    center = drawn[0][0].center() * image.devicePixelRatio()
                    assert image.toImage().pixelColor(center.toPoint()).red() > 220
                line = replace(clutch, opponents=1, players=((6, 0, 0, b''), mask))
                timeline.highlights.markers[:] = [line]
                bar.refresh(force=True)
                move(clutch_pos)
                assert replay_preview._clutch_heading(line, 0)[0] == '右方'
                assert replay_preview._clutch_heading(line, 1)[0] == '左方'
                initial = preview_card.geometry()
                assert picture.video.rect().contains(initial)
                settled = replace(line, outcome='lost')
                timeline.highlights.markers[:] = [settled]
                bar.refresh(force=True)
                assert preview_card.geometry() == initial and preview_card.marker == settled
                assert '1v1 · 失败' in preview_card.caption
                assert replay_preview._clutch_heading(settled, 0)[0] == '独守方 · 失败'
                assert replay_preview._clutch_heading(settled, 1)[0] == '对手 · 获胜'
                direct = replace(line, outcome='right', players=line.players[::-1])
                timeline.highlights.markers[:] = [direct]
                bar.refresh(force=True)
                assert preview_card.geometry() == initial and '1v1 · 右方获胜' in preview_card.caption
                assert replay_preview._clutch_heading(direct, 1)[0] == '右方 · 获胜'
                preview_card.grab()
                # Highest roster count at the narrowest preview setting.
                crowded = replace(line, opponents=5, outcome='won',
                                  players=tuple((i, *mask[1:]) for i in (6, 1, 2, 3, 4, 5)))
                timeline.highlights.markers[:] = [crowded]
                bar.refresh(force=True)
                assert '1v5 · 获胜' in preview_card.caption
                assert picture.video.rect().contains(preview_card.geometry())
                drawn = []
                with patch.object(replay_preview, '_paint_name', collect_names):
                    preview_card.grab()
                    assert len(drawn) == 6
                    for rect, _ in drawn:
                        assert preview_card.rect().contains(rect.toAlignedRect()) and rect.height() >= 13
                # Scored match markers share the player layouts and refresh
                # while the pointer stays still. A quiet round has no rooms.
                candidate = replace(crowded, kind='match', score=89, outcome='', reason='残局交锋')
                timeline.highlights.markers[:] = [candidate, multiple, clutch, reaction]
                bar.refresh(force=True)
                move(top)
                assert preview_card.caption == '候选 · 残局交锋 · 89 分  00:50'
                assert tooltip.call_args.args[1].splitlines() == ['比赛高光候选 · 残局交锋 · 评分 89', '点击提前最多 8 秒回看']
                before = preview_card.geometry()
                orange = slider.grab().toImage().pixelColor(column, round(2 * scale))
                featured = replace(candidate, score=90, outcome='won', reason='1v5 翻盘')
                timeline.highlights.markers[0] = featured
                bar.refresh(force=True)
                assert preview_card.geometry() == before and preview_card.marker == featured
                assert preview_card.caption == '高光 · 1v5 翻盘 · 90 分  00:50'
                assert tooltip.call_args.args[1].splitlines()[0] == '比赛高光 · 1v5 翻盘 · 评分 90'
                gold = slider.grab().toImage().pixelColor(column, round(2 * scale))
                assert gold.green() > orange.green() + 20
                # A high signal score alone does not turn a candidate gold.
                signal = replace(match, stamp=175, score=94)
                timeline.highlights.markers.append(signal)
                bar.refresh(force=True)
                sx = next(px for px, event in slider.marker_points() if event == signal)
                assert slider.grab().toImage().pixelColor(int(sx * scale), round(2 * scale)).green() < gold.green() - 20
                if output:
                    assert picture.status_label.grab().save(str(output / f'scoring-{width}.png'))
                drawn = []
                with patch.object(replay_preview, '_paint_name', collect_names):
                    preview_card.grab()
                    assert len(drawn) == 6
                personal = replace(match, reason='回合四杀', score=98, credits=((2, 4, 4),), kills=4, players=(mask,))
                timeline.highlights.markers[0] = personal
                bar.refresh(force=True)
                assert '3 路响应 · 2 路音量突增 · 弹幕峰值 4.2 倍' in tooltip.call_args.args[1]
                assert preview_card.caption == '高光 · 回合四杀 · 98 分  00:50'
                drawn = []
                with patch.object(replay_preview, '_paint_name', collect_names):
                    preview_card.grab()
                    assert [player for _, player in drawn] == [mask]
                timeline.highlights.markers[0] = replace(personal, players=())
                bar.refresh(force=True)
                assert not preview_card.player_height and preview_card.width() >= 220
                assert picture.video.rect().contains(preview_card.geometry())
                preview_card.grab()
                preview_card.show_target(150, '00:50 / 01:40')
                assert preview_card.marker is None and not preview_card.player_height
                assert preview_card.geometry() == replay_preview.preview_geometry(width, picture.video.height(), .1)
                move(QPoint(4, 3))
                assert preview_card.isHidden()
            timeline.highlights.markers[:] = markers
            bar.refresh(force=True)

        with patch.object(bar.preview, 'show_target') as preview, patch.object(bar.preview, 'dismiss') as dismiss:
            move(bottom)
            assert preview.call_args.args[0] == 150 and '主播反应' in tooltip.call_args.args[1]
            move(top)
            assert '比赛高光' in tooltip.call_args.args[1] and '4.2 倍' in tooltip.call_args.args[1]
            move(QPoint(points[single], 6))
            assert preview.call_args.args[0] == 125 and tooltip.call_args.args[1].splitlines()[0] == '击杀 · 1 次'
            move(kill_pos)
            assert preview.call_args.args[0] == 150
            assert tooltip.call_args.args[1].splitlines() == ['击杀 · 4 次', '点击提前最多 8 秒回看']
            move(clutch_pos)
            assert preview.call_args.args == (150, '残局 · 1v3  00:50')
            assert tooltip.call_args.args[1].splitlines() == ['残局 · 1v3', '胜负未确认', '点击提前最多 8 秒回看']
            move(QPoint(4, 3))
            assert bar.hover_marker is None and dismiss.called and preview.call_count == 5
            viewer.seek_replay.assert_not_called()
            for pos, marker in ((top, match), (kill_pos, multiple), (clutch_pos, clutch), (bottom, reaction)):
                QTest.mousePress(slider, Qt.LeftButton, pos=pos)
                assert slider.pressed_marker == marker
                QTest.mouseRelease(slider, Qt.LeftButton, pos=pos)
                viewer.seek_replay.assert_called_once_with(142)
                viewer.seek_replay.reset_mock()
            QTest.mouseClick(slider, Qt.LeftButton, pos=QPoint(points[isolated], 8))
            viewer.seek_replay.assert_called_once_with(167)
            viewer.seek_replay.reset_mock()
            QTest.mouseClick(slider, Qt.LeftButton, pos=QPoint(points[single], 6))
            viewer.seek_replay.assert_called_once_with(117)
            viewer.seek_replay.reset_mock()
            viewer.multi_recorder = object()
            for pos in (kill_pos, clutch_pos, QPoint(points[isolated], 8)):
                move(pos)
                assert '录制中' in tooltip.call_args.args[1]
                QTest.mouseClick(slider, Qt.LeftButton, pos=pos)
                assert '录制中' in tooltip.call_args.args[1]
                viewer.seek_replay.assert_not_called()
            for marker in (match, featured):
                timeline.highlights.markers[:] = [marker]
                bar.refresh(force=True)
                assert slider.marker_at(bottom) == marker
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
    return dict(passed=True, narrow=True, simultaneous=True, kills=True, clutch=True, hover=True, preroll=8,
                clutch_results=True, duels=True, multikills=True, player_preview=True, event_scoring=True,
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
