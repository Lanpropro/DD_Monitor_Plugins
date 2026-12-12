"""Screen-off Windows host/package/libmpv integration using silent local media."""
import argparse
import json
from contextlib import ExitStack
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

parser = argparse.ArgumentParser()
parser.add_argument('--host', type=Path, required=True)
parser.add_argument('--package', type=Path, required=True)
parser.add_argument('--screenshots', type=Path)
args = parser.parse_args()
sys.path[:0] = [str(args.host.resolve()), str(args.host.resolve() / 'dev')]
os.environ['QT_QPA_PLATFORM'] = 'windows'
os.environ['DDM_NO_SAVE'] = '1'
os.environ['PATH'] = str(args.host.resolve()) + os.pathsep + os.environ['PATH']

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtGui import QEnterEvent, QImage, QMouseEvent, QPixmap
from PySide6.QtWidgets import QApplication
from ddm.app import MainWindow
from ddm.config import DEFAULT_SETTINGS
from ddm.plugins import PluginContext, PluginManager
from selfcheck_recording import isolated_window_tasks
from selfcheck_mpv_com_lifetime import apartment
from unittest.mock import patch
from ddm import config, images
from ddm.recording import input_args

app = QApplication.instance() or QApplication([])


def wait_for(predicate, timeout=12):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(.02)
    raise AssertionError('Native integration timed out')


def item_for_path(grid, path):
    return next((grid.item(i) for i in range(grid.count()) if grid.item(i).data(Qt.UserRole) == path), None)


with tempfile.TemporaryDirectory(prefix='ddcut-native-') as directory, isolated_window_tasks(), ExitStack() as cleanup:
    root = Path(directory)
    cleanup.enter_context(patch.object(images, 'REPO', str(root)))
    source = root / 'local.mp4'
    subprocess.run([shutil.which('ffmpeg'), '-y', '-hide_banner', '-loglevel', 'error',
        '-f', 'lavfi', '-i', 'testsrc2=size=320x180:rate=30',
        '-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo', '-t', '38',
        '-c:v', 'libx264', '-threads', '1', '-g', '30', '-c:a', 'aac', str(source)], check=True,
        creationflags=subprocess.CREATE_NO_WINDOW)
    window = MainWindow([], [], layout_id='1x1', state={'settings': {
        **DEFAULT_SETTINGS, 'close_behavior': 'exit', 'recording_dir': directory}})
    cleanup.callback(window.close)
    window.setAttribute(Qt.WA_ShowWithoutActivating)
    window.move(-30000, -30000)
    window.resize(1440, 900)
    window.show()
    manager = PluginManager(window=window, plugins_dir=str(root / 'plugins'), enabled=['ddcut_replay'])
    assert manager.install_zip(str(args.package.resolve())) == 'ddcut_replay'
    plugin = manager._load_module('ddcut_replay', str(root / 'plugins/ddcut_replay/plugin.py'))
    context = PluginContext(manager, 'ddcut_replay')
    with patch.object(config, 'data_root', return_value=str(root)):
        plugin.on_load(context)
        plugin.set_recording_settings_takeover(True)
        plugin.set_capture_mode('clip')
        manager.plugins.append(plugin)
        ui = sys.modules[type(plugin).__module__ + '.workspace']
        Workspace = ui.Workspace
        view = Workspace(plugin)
        plugin.workspace = view
        view.setAttribute(Qt.WA_ShowWithoutActivating)
        view.move(-30000, -30000)
        assert context.show_workspace(view)
        assert not view.isWindow()
        plugin.hub.add_entry({'path': str(source), 'title': '本地静音验证', 'created_at': time.time()})
        view.show_home()
        quick = view.home.watch
        wait_for(lambda: (plugin.poll() or True) and quick.ready and quick.preview.core.time_pos is not None)
        assert quick.surface.currentWidget() is quick.preview
        assert quick.preview.core.pause and quick.preview.position() < .1
        assert not quick.edit_selection.isEnabled()
        view.load_entry({'path': str(source), 'title': '本地静音验证', 'created_at': time.time()})
        wait_for(lambda: (plugin.poll() or True) and view.preview.core is not None)
        wait_for(lambda: view.preview.position() > .1)
        assert view.preview.core.mute
        view.preview.seek(2)
        wait_for(lambda: view.preview.position() >= 1.9)
        view.toggle_play()
        assert view.preview.core.pause
        picture = root / 'native-frame.png'
        view.preview.core.command('screenshot-to-file', str(picture), 'video')
        image = QImage(str(picture))
        assert image.width() == 320 and image.height() == 180
        assert image.pixelColor(20, 20) != image.pixelColor(280, 20)
        view.review_back.click()
        assert view.library_review.currentWidget() is view.home
        quick = view.home.watch
        assert quick.play.accessibleName() == '播放' and not quick.play.text()
        assert abs(quick.position - 2) < .2
        saved = json.loads(plugin.hub.state_file.read_text(encoding='utf-8'))['preferences']['last_home_review']
        assert saved == {'path': str(source), 'position': quick.position}
        other = root / 'alternate.mp4'
        shutil.copyfile(source, other)
        events = [{'time': 2 + i / 10, 'text': '本地回看测试', 'mode': 1, 'color': '#ffffff'} for i in range(24)]
        events.append({'kind': 'super_chat', 'id': 'home-sc', 'time': 1.6, 'duration': 15, 'price': 30,
                       'uname': '本地用户', 'text': '独立醒目留言', 'face': 'https://offline.invalid/avatar.png'})
        cleanup.enter_context(patch('ddm.super_chat.load_cached_image', return_value=QPixmap.fromImage(image)))
        ui.write_json(other.with_suffix('.danmaku.json'), events)
        plugin.hub.add_entry({'path': str(other), 'title': '第二份素材', 'created_at': time.time() - 30})
        view.refresh_library()
        assets = view.home.assets
        assets.scrollToItem(item_for_path(assets, str(other)))
        app.processEvents()
        second = item_for_path(assets, str(other))
        assert assets.itemWidget(second).image.height() >= 100
        viewport = assets.viewport()
        point = assets.visualItemRect(second).topLeft() + QPoint(48, 40)
        app.sendEvent(viewport, QMouseEvent(QEvent.MouseMove, point, viewport.mapToGlobal(point),
                                          Qt.NoButton, Qt.NoButton, Qt.NoModifier))
        hover = view.home.hover_preview
        wait_for(lambda: hover.isVisible() and hover.session.position > .15)
        session, job = hover.session, hover.job
        assert hover.path == str(other) and session.core.mute
        assert hover.slider.isEnabled() and not session.image.isNull()
        point = hover.mute.rect().center()
        app.sendEvent(hover.mute, QEnterEvent(point, hover.mute.mapTo(window, point), hover.mute.mapToGlobal(point)))
        assert hover.volume.isVisible() and hover.volume.orientation() == Qt.Vertical
        QTest.mouseClick(hover.mute, Qt.LeftButton)
        wait_for(lambda: not session.core.mute)
        QTest.mouseClick(hover.volume, Qt.LeftButton, pos=QPoint(13, round(hover.volume.height() * .7)))
        wait_for(lambda: 0 < session.core.volume < 50 and round(session.core.volume) == hover.volume.value())
        assert hover.volume_label.text() == str(hover.volume.value())
        assert hover.volume_panel.width() == hover.mute.width()
        assert hover.chat.isEnabled() and hover.heat.isEnabled()
        hover.chat.click()
        hover.heat.click()
        wait_for(lambda: hover.scene and any(hover.density))
        wait_for(lambda: session.position > 2.3)
        # Windows may skip queued paint events for the off-screen host.
        assert not hover.grab().isNull() and hover.scene.cache
        assert quick.preview.core.mute and quick.volume.value() == 50
        hover.chat.click()
        hover.heat.click()
        slider = hover.slider
        QTest.mousePress(slider, Qt.LeftButton, pos=QPoint(10, 10))
        QTest.mouseMove(slider, slider.rect().center())
        wait_for(lambda: session.core.pause and abs(session.position - session.duration / 2) < .5)
        QTest.mouseRelease(slider, Qt.LeftButton, pos=QPoint(round(slider.width() * .75), 10))
        wait_for(lambda: not session.core.pause and session.position > session.duration * .7)
        assert view.current['path'] == str(source) and abs(quick.position - 2) < .2
        QTest.mouseClick(hover, Qt.LeftButton, pos=QPoint(30, 26))
        wait_for(job.done)
        job.result()
        assert session.core is None and not hover.isVisible()
        wait_for(lambda: (plugin.poll() or True) and quick.ready and quick.preview.core.time_pos is not None)
        assert view.library_review.currentWidget() is view.home and view.current['path'] == str(other)
        assert quick.preview.core.pause and quick.preview.position() < .1
        paused_picture = root / 'home-paused.png'

        def capture_paused_picture():
            try:
                quick.preview.core.command('screenshot-to-file', str(paused_picture), 'video')
                return True
            except SystemError:
                return False  # mpv can publish time-pos before its first frame is ready.

        wait_for(capture_paused_picture)
        paused_frame = QImage(str(paused_picture))
        assert paused_frame.size() == image.size()
        assert paused_frame.pixelColor(20, 20) != paused_frame.pixelColor(280, 20)
        view.set_home_watch_visible(False)
        assert quick.preview.core is None and quick.isHidden()
        assert view.home.assets.max_columns == 5
        assert view.home.show_watch.isVisible()
        view.home.show_watch.click()
        wait_for(lambda: (plugin.poll() or True) and quick.ready and quick.preview.core.time_pos is not None)
        assert quick.preview.core.pause and quick.preview.position() < .1
        quick.mute.click()
        assert not quick.preview.core.mute and quick.mute.accessibleName() == '静音'
        quick.mute.click()
        assert quick.preview.core.mute
        quick.volume.setValue(67)
        assert round(quick.preview.core.volume) == 67 and not quick.preview.core.mute
        assert quick.volume_label.text() == '67%'
        assert quick.play.objectName() == quick.mute.objectName() == quick.chat.objectName()
        quick.play.click()
        wait_for(lambda: quick.preview.position() > .2)
        quick.play.click()
        assert quick.preview.core.pause
        view.seek_home(2)
        wait_for(lambda: abs(quick.position - 2) < .1)
        def review_geometry():
            app.processEvents()
            return quick.surface.geometry(), quick.transport.geometry(), quick.timeline.geometry()

        geometry = review_geometry()
        quick.marks.click()
        quick.marks.click()
        assert len(view.current['markers']) == 1 and review_geometry() == geometry
        assert quick.timeline.selected_markers == {0}
        quick.in_point.click()
        assert quick.timeline.selected_endpoints == {0} and review_geometry() == geometry
        assert not quick.edit_selection.isEnabled()
        assert quick.timeline.endpoints[0] is not None and quick.timeline.endpoints[1] is None
        assert not view.current['ranges']
        marker_x = quick.timeline.x_for(quick.timeline.endpoints[0])
        marker_y = quick.timeline.range_track().top()
        shot = quick.timeline.grab()
        ratio = shot.devicePixelRatio()
        pixels = shot.toImage()
        assert any(pixels.pixelColor(x, y).name() == '#ffffff'
                   for x in range(round((marker_x + 3) * ratio), round((marker_x + 7) * ratio))
                   for y in range(round((marker_y - 1) * ratio), round((marker_y + 1) * ratio)))
        view.seek_home(5)
        wait_for(lambda: abs(quick.position - 5) < .1)
        quick.out_point.click()
        assert quick.timeline.selected_endpoints == {1} and review_geometry() == geometry
        assert quick.edit_selection.isEnabled()
        assert len(view.current['markers']) == 1 and len(view.current['ranges']) == 1
        timeline = quick.timeline
        original = dict(view.current['ranges'][0])
        progress_y = round(timeline.track().center().y())
        QTest.mousePress(timeline, Qt.LeftButton, pos=QPoint(round(timeline.x_for(original['end'])), progress_y))
        assert timeline.dragging == 'seek'
        QTest.mouseMove(timeline, QPoint(round(timeline.x_for(7)), progress_y))
        QTest.mouseRelease(timeline, Qt.LeftButton, pos=QPoint(round(timeline.x_for(7)), progress_y))
        wait_for(lambda: abs(quick.position - 7) < .15)
        assert view.current['ranges'][0] == original
        range_y = round(timeline.range_track().center().y())
        QTest.mousePress(timeline, Qt.LeftButton, pos=QPoint(round(timeline.x_for(original['start'])), range_y))
        assert timeline.dragging == 'start'
        QTest.mouseMove(timeline, QPoint(round(timeline.x_for(3)), range_y))
        QTest.mouseRelease(timeline, Qt.LeftButton, pos=QPoint(round(timeline.x_for(3)), range_y))
        assert abs(view.current['ranges'][0]['start'] - 3) < .15
        assert abs(quick.position - 7) < .15
        quick.marks.click()
        mark = QPoint(round(timeline.x_for(timeline.markers[0]['time'])), timeline.marker_y())
        keep = QPoint(round(timeline.x_for(timeline.markers[1]['time'])), timeline.marker_y())
        out = QPoint(round(timeline.x_for(timeline.endpoints[1])), range_y)
        QTest.mouseClick(timeline, Qt.LeftButton, pos=mark)
        assert timeline.selected_markers == {0} and not timeline.selected_endpoints
        QTest.mouseClick(timeline, Qt.LeftButton, Qt.ControlModifier, pos=keep)
        assert timeline.selected_markers == {0, 1}
        QTest.mouseClick(timeline, Qt.LeftButton, Qt.ControlModifier, pos=keep)
        QTest.mouseClick(timeline, Qt.LeftButton, Qt.ControlModifier, pos=out)
        assert timeline.selected_markers == {0} and timeline.selected_endpoints == {1}
        assert quick.stamp.toolTip().startswith('已选 2 项')
        assert abs(quick.position - 7) < .15
        quick.delete_points.click()
        assert review_geometry() == geometry
        assert len(timeline.markers) == 1 and abs(timeline.markers[0]['time'] - 7) < .15
        assert not view.current['ranges'] and timeline.endpoints[0] is not None and timeline.endpoints[1] is None
        assert not quick.edit_selection.isEnabled()
        assert not quick.delete_points.isEnabled() and quick.clear_all.isEnabled()
        quick.clear_all.click()
        assert not timeline.markers and timeline.endpoints == (None, None) and not quick.clear_all.isEnabled()
        assert review_geometry() == geometry
        stored = json.loads(plugin.hub.state_file.read_text(encoding='utf-8'))
        changed = next(item for item in stored['entries'] if item['path'] == str(other))
        assert not changed['markers'] and not changed['ranges']
        view.seek_home(2)
        wait_for(lambda: abs(quick.position - 2) < .1)
        quick.marks.click()
        quick.in_point.click()
        view.seek_home(5)
        wait_for(lambda: abs(quick.position - 5) < .1)
        quick.out_point.click()
        wait_for(lambda: bool(quick.timeline.heat_points))
        quick.heat.click()
        assert not quick.timeline.heat_points
        quick.heat.click()
        assert quick.timeline.heat_points
        layer = quick.preview.super_chats
        wait_for(lambda: layer.isVisible() and 'home-sc' in layer.cards)
        quick.chat.click()
        assert not view.preview.chat.enabled and not layer.enabled and not layer.isVisible()
        quick.chat.click()
        assert view.preview.chat.enabled and layer.enabled
        wait_for(layer.isVisible)
        card = layer.cards['home-sc']
        assert card.name.text() == '本地用户' and card.avatar_image.pixmap is not None
        assert card.close_button.isVisible()
        layer.presentation.configure({'super_chat_collapse_delay': 1})
        wait_for(lambda: layer.presentation.is_collapsed('home-sc') and card.message.isHidden())
        QTest.mouseClick(card.header, Qt.LeftButton)
        wait_for(lambda: card.message.isVisible())
        assert all(event['kind'] != 'super_chat' for event in quick.preview.chat.events)
        if args.screenshots:
            args.screenshots.mkdir(parents=True, exist_ok=True)
            assert layer.grab().save(str(args.screenshots / 'ddcut-home-super-chat.png'))
        QTest.mouseClick(card.close_button, Qt.LeftButton)
        wait_for(lambda: not layer.isVisible())
        assert 'home-sc' in layer.dismissed
        quick.chat.click()
        assert not layer.enabled
        shortcut = view.home.shortcuts.buttons[0]
        assert shortcut.accessibleName() == '素材预览'
        assert shortcut.x() < view.home.shortcuts.buttons[1].x()
        QTest.mouseClick(shortcut, Qt.LeftButton)
        wait_for(lambda: view.resume_position is None and view.preview.position() > 4.8)
        assert quick.preview.core is None and view.preview.core.pause and view.review_panel.isVisible()
        badge = view.review_screen.pause
        wait_for(badge.isVisible)
        assert (badge.geometry().center() - view.preview.geometry().center()).manhattanLength() <= 2
        QTest.mouseClick(view.preview, Qt.LeftButton, pos=view.preview.rect().center())
        wait_for(lambda: not view.preview.core.pause and badge.isHidden())
        view.preview.core.command('keypress', 'MBTN_LEFT')
        wait_for(lambda: view.preview.core.pause and badge.isVisible())
        assert len(view.current['markers']) == 1 and len(view.current['ranges']) == 1
        assert not view.review_chat.isChecked()
        layout = view.review_layout
        preview_core = view.preview.core
        assert layout.widget(1).width() == layout.width()
        assert view.review_assets.mapTo(layout, view.review_assets.rect().bottomLeft()).y() < layout.widget(1).y()
        horizontal = layout.upper.handle(1)
        initial_width = layout.upper.sizes()[0]
        QTest.mousePress(horizontal, Qt.LeftButton, pos=horizontal.rect().center())
        QTest.mouseMove(horizontal, horizontal.rect().center() + QPoint(55, 0))
        QTest.mouseRelease(horizontal, Qt.LeftButton, pos=horizontal.rect().center())
        assert layout.upper.sizes()[0] > initial_width
        vertical = layout.handle(1)
        initial_height = layout.sizes()[1]
        QTest.mousePress(vertical, Qt.LeftButton, pos=vertical.rect().center())
        QTest.mouseMove(vertical, vertical.rect().center() - QPoint(0, 55))
        QTest.mouseRelease(vertical, Qt.LeftButton, pos=vertical.rect().center())
        assert layout.sizes()[1] > initial_height
        assert view.preview.core is preview_core
        native_handle = int(view.preview.winId())
        layout.swap_pane(0, 'player')
        app.processEvents()
        assert layout.upper.indexOf(view.review_player) == 0
        assert view.preview.core is preview_core and int(view.preview.winId()) == native_handle
        layout.swap_pane(0, 'materials')
        app.processEvents()
        assert layout.upper.indexOf(view.review_player) == 1
        view.review_volume.setValue(57)
        assert round(preview_core.volume) == 57 and not preview_core.mute
        view.set_material_chat_option('chat_speed', 1.5)
        assert view.current['chat_speed'] == 1.5 and view.preview.chat.speed == 1.5
        assert not view.review_chat.isChecked() and not view.preview.super_chats.enabled
        view.review_chat.click()
        assert view.preview.chat.enabled and view.preview.super_chats.enabled
        wait_for(lambda: bool(view.preview.chat.visible) and view.preview.super_chats.isVisible())
        view.review_chat.click()
        assert not view.preview.chat.visible and not view.preview.super_chats.isVisible()
        view.review_chat.click()
        view.set_review_sc(False)
        assert not view.preview.super_chats.enabled
        assert view.preview.chat.enabled
        wait_for(lambda: bool(view.timeline.waveform))
        view.add_range(8, 9)
        view.select_range(0)
        view.review_back.click()
        wait_for(lambda: (plugin.poll() or True) and quick.ready and quick.edit_selection.isEnabled())
        assert quick.delete_points.geometry().right() < quick.clear_all.geometry().left() < quick.chat.geometry().left()
        assert quick.clear_all.geometry().left() - quick.delete_points.geometry().right() <= 12
        start, end = quick.timeline.endpoints
        visited = []
        def track_page(index):
            visited.append(view.library_review.widget(index))
        view.library_review.currentChanged.connect(track_page)
        QTest.mouseClick(quick.edit_selection, Qt.LeftButton)
        wait_for(lambda: (plugin.poll() or True) and view.library_review.currentWidget() is view.project_editor)
        view.library_review.currentChanged.disconnect(track_page)
        document = view.project_editor.document
        assert visited == [view.project_editor]
        assert not quick.ready and quick.preview.core is None
        assert document.path.is_file()
        assert document.data['free_tracks']
        videos = [item for item in document.data['layers'] if item['kind'] == 'video']
        assert [(item['source'], item['in'], item['duration']) for item in videos] == [(str(other), start, end-start)]
        view.project_editor.leave()
        assert view.project_views.currentWidget() is view.project_grid
        assert view.project_list.topLevelItem(0).text(3) == '1'
        view.show_home()
        view.home.archive.click()
        view.category.setValue('archive')
        app.processEvents()
        old_core = view.preview.core
        card = view.library.visualItemRect(view.library.item(0))
        QTest.mouseClick(view.library.viewport(), Qt.LeftButton, pos=card.center())
        view.open_button.click()
        wait_for(lambda: (plugin.poll() or True) and view.preview.core is not old_core)
        wait_for(lambda: view.preview.position() > .1)
        card_core = view.preview.core
        view.refresh_library()
        app.processEvents()
        assert view.preview.core is card_core and view.review_panel.isVisible()
        view.inpoint.setValue(.5)
        view.outpoint.setValue(2)
        assert not view.current['ranges'] and view.new_range_button.isEnabled()
        view.new_range_button.click()
        assert view.current['selection'] == [.5, 2] and view.export_button.isEnabled()
        assert view.tabs.count() == 1 and view.review_page is view.library_page
        assert view.review_assets.isVisible() and view.tools.isVisible()
        assert view.listing.isHidden() and view.filters.isHidden()
        view.inspector_minimize.click()
        app.processEvents()
        assert view.tools.isHidden()
        view.review_restore['inspector'].click()
        assert view.tools.isVisible()
        view.play_selection()
        wait_for(lambda: not view.selection_playing and view.preview.core.pause)
        assert abs(view.preview.position() - 2) < .12
        original_core = view.preview.core
        original_geometry = (view.preview.geometry(), view.inspector.geometry(), view.timeline.geometry())
        view.toggle_tasks(True)
        app.processEvents()
        assert view.task_panel.isVisible() and view.preview.core is original_core
        assert view.task_panel.isWindow() and view.tools.isVisible()
        assert (view.preview.geometry(), view.inspector.geometry(), view.timeline.geometry()) == original_geometry
        view.tabs.setCurrentWidget(view.library_page)
        app.processEvents()
        assert view.task_panel.isVisible()
        view.toggle_tasks(False)
        view.tabs.setCurrentWidget(view.review_page)
        app.processEvents()
        assert view.task_panel.isHidden() and view.review_panel.isVisible()
        assert view.tabs.width() >= view.content.width() - 8, (view.tabs.geometry(), view.content.geometry())
        if args.screenshots:
            from ddm import theme
            args.screenshots.mkdir(parents=True, exist_ok=True)
            window.resize(1440, 900)
            for mode in ('dark', 'light'):
                theme.apply(mode)
                window.setStyleSheet(theme.qss())
                app.processEvents()
                window.grab().save(str(args.screenshots / f'ddcut-software-{mode}.png'))
                view.toggle_tasks(True)
                app.processEvents()
                view.task_panel.grab().save(str(args.screenshots / f'ddcut-software-tasks-{mode}.png'))
                view.toggle_tasks(False)
                view.tabs.setCurrentWidget(view.library_page)
                app.processEvents()
                window.grab().save(str(args.screenshots / f'ddcut-software-library-{mode}.png'))
                view.tabs.setCurrentWidget(view.review_page)
        baseline = apartment()
        assert baseline[0] == 0 and baseline[1] in (0, 3), f'Expected Qt STA, got {baseline}'
        view.close()
        assert apartment() == baseline, f'Closing archive preview changed Qt COM: {baseline} -> {apartment()}'
        assert view.preview.core is None and not plugin.hub.closed
        tile = window.wall.tiles[0]
        for cached in (Path(images.room_cover_path('offline')), Path(images.room_avatar_path('offline'))):
            cached.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(picture, cached)
        tile.set_room({'uname': '本地录制', 'title': '本地媒体回看验证', 'platform': 'bilibili', 'room_id': 'offline', 'live': False})
        tile.room['live'] = True
        tile.stream_url, tile.stream_headers, tile.stream_codec = str(source), {}, 'avc'
        window.settings.update(recording_lock_quality=False, recording_format='ts', recording_replay_enabled=False)
        with patch('ddm.recording.input_args', side_effect=lambda url, headers: ['-re', *input_args(url, headers)]):
            tile.recording_button.click()
            session = window.recorder.sessions[tile]
            plugin.open_for(tile)
            wait_for(lambda: (plugin.poll() or True) and view.live_source is not None and view.current and view.current['path'] != str(source))
            wait_for(lambda: view.preview.position() > .1)
            first_duration = view.current['duration']
            wait_for(lambda: (plugin.poll() or True) and view.current['duration'] > first_duration + 1)
            assert session.process.poll() is None and view.preview.core.mute
            manager.emit('danmaku.message', room_id='offline', message={'kind': 'danmaku', 'text': 'local highlight check'})
            session.update_review()
            chat = Path(session.review_info()['danmaku_path'])
            assert 'local highlight check' in chat.read_text(encoding='utf-8')
            assert all('wall_start' in part for part in session.review_info()['segments'])
            view.toggle_editor(True)
            view.tools.setCurrentWidget(view.highlights_page)
            assert view.tools.currentWidget() is view.highlights_page and view.tools.isVisible()
            view.inspector_minimize.click()
            original_core = view.preview.core
            view.tabs.setCurrentWidget(view.library_page)
            app.processEvents()
            row = view.recording_panel.rows[0]
            assert row.action.accessibleName().startswith('回看') and row.height() <= 48
            if args.screenshots:
                from ddm import theme
                for mode in ('dark', 'light'):
                    theme.apply(mode)
                    window.setStyleSheet(theme.qss())
                    app.processEvents()
                    window.grab().save(str(args.screenshots / f'ddcut-software-recording-list-{mode}.png'))
            view.tabs.setCurrentWidget(view.review_page)
            assert view.preview.core is original_core
            view.preview.core.pause = True
            view.seek_live_edge()
            wait_for(lambda: view.resume_position is None)
            wait_for(lambda: view.preview.position() > first_duration - .5)
            view.preview.core.command('screenshot-to-file', str(picture), 'video')
            image = QImage(str(picture))
            assert image.width() == 320 and image.height() == 180
            assert image.pixelColor(20, 20) != image.pixelColor(280, 20)
            view.toggle_mute()
            wait_for(lambda: view.preview.core.current_ao == 'wasapi')
            live_path = view.current['path']
            view.close()
            assert apartment() == baseline, f'Closing live preview changed Qt COM: {baseline} -> {apartment()}'
            assert not session.stopping and session.process.poll() is None
            tile.recording_button.click()
            wait_for(lambda: tile not in window.recorder.sessions)
            assert '#EXT-X-ENDLIST' in Path(live_path).read_text(encoding='utf-8')
        plugin.open()
        view.show_library()
        view.category.setValue('archive')
        wait_for(lambda: (plugin.poll() or True) and item_for_path(view.library, live_path))
        view.library.scrollToItem(item_for_path(view.library, live_path))
        app.processEvents()
        item = item_for_path(view.library, live_path)
        QTest.mouseClick(view.library.viewport(), Qt.LeftButton, pos=view.library.visualItemRect(item).center())
        view.open_button.click()
        wait_for(lambda: view.current and view.current['path'] == live_path and view.preview.position() > .1)
        assert view.live_source is None and view.review_panel.isVisible()
        assert apartment() == baseline
        view.close()
        assert apartment() == baseline, f'Closing saved HLS changed Qt COM: {baseline} -> {apartment()}'
        plugin.set_capture_mode('original')
        window.settings.update(recording_format='mp4', recording_codec='copy')
        with patch('ddm.recording.input_args', side_effect=lambda url, headers: ['-re', *input_args(url, headers)]):
            tile.recording_button.click()
            session = window.recorder.sessions[tile]
            plugin.open()
            view.show_home()
            view.refresh_sources()
            row = view.recording_panel.rows[0]
            assert row.elapsed.isVisible() and row.action.accessibleName().startswith('回看')
            QMessageBox = ui.QMessageBox
            with patch.object(QMessageBox, 'information') as details:
                QTest.mouseClick(row, Qt.LeftButton)
            details.assert_not_called()
            assert view.review_panel.isVisible() and view.review_assets.category.value() == 'live'
            assert view.pending_live and not view.task_panel.isVisible()
            wait_for(lambda: (plugin.poll() or True) and view.current and view.current.get('kind') == 'snapshot', timeout=22)
            wait_for(lambda: view.preview.position() > .1)
            assert view.current['session_id'] == session.session_id
            assert 0 < view.current['duration'] < 38 and view.live_source is None
            assert not view.task_panel.isVisible() and not window.recorder._part_leases
            assert session.process.poll() is None and not session.stopping
            view.close()
            assert apartment() == baseline
            tile.recording_button.click()
            wait_for(lambda: tile not in window.recorder.sessions)
        manager.unload()
        assert plugin.hub.closed and not window.recorder._part_leases
    window.close()
    app.processEvents()
print('PASS: installed ZIP, paused home playback and handoff, native libmpv picture/seek/pause and WASAPI teardown, original recording and live-to-history reopen; no foreground activation')
