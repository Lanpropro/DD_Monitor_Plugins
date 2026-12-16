"""Check F1 Play sidebar drops and optionally sample an imported live channel."""
import argparse
from copy import deepcopy
from PySide6.QtCore import QEvent, Qt
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QPushButton, QWidget
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]

def drag_card(window, room_id, viewer):
    from PySide6.QtCore import QMimeData, QPoint
    from PySide6.QtGui import QPixmap
    from PySide6.QtTest import QTest
    from ddm.card_drop import DURATION_MS
    from ddm.sidebar_drag import ROOM_MIME

    session = window.sidebar.drag_session
    item = next(item for item in window.sidebar.items() if item.room['room_id'] == room_id)
    mime = QMimeData()
    mime.setData(ROOM_MIME, room_id.encode())
    ghost = QPixmap(32, 32)
    ghost.fill(Qt.transparent)
    position = viewer.picture.mapToGlobal(viewer.picture.rect().center())
    # The isolated window does not take focus. Test the real sidebar drag
    # dispatch within this window even if another application covers it.
    with patch('ddm.sidebar_drag.widget_at', side_effect=lambda point:
               viewer.picture.childAt(viewer.picture.mapFromGlobal(point)) or viewer.picture):
        assert session.start(item, mime, ghost, QPoint(), position)
        assert session.finish()
    QTest.qWait(DURATION_MS + 30)


def check_mask(window, page, directory):
    from math import isclose
    from PySide6.QtGui import QColor, QImage

    skins = Path(directory) / 'utils' / 'skins'
    skins.mkdir(parents=True, exist_ok=True)
    wallpaper = QImage(24, 24, QImage.Format_RGB32)
    wallpaper.fill(QColor('#ff3178'))
    assert wallpaper.save(str(skins / 'f1-mask.png'))
    window.settings.update(skin_background='utils/skins/f1-mask.png', skin_mask=65, skin_mask_enabled=True)
    window.refresh_skin()
    assert page.skin_visible and isclose(page.panel_alpha, .72 + .28 * .65)
    window.settings['skin_mask'] = 83
    window.refresh_skin()
    assert isclose(page.panel_alpha, .72 + .28 * .83)
    window.settings['skin_mask_enabled'] = False
    window.refresh_skin()
    assert isclose(page.panel_alpha, .72)
    window.settings['skin_mask_enabled'] = True
    window.refresh_skin()
    assert isclose(page.panel_alpha, .72 + .28 * .83)


def check_entry_icon(window, directory, evidence):
    from ddm.plugin_store_ui import PluginStoreLogo
    from ddm.settings_plugins import PluginSettingsPage
    from ddm.workspace_controls import WorkspaceIcon
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QIcon, QImage
    from PySide6.QtTest import QTest

    key = ('f1_play', 'entry')
    icons = Path(directory) / 'f1_play'
    themed = QIcon(WorkspaceIcon(QIcon(str(icons / 'icon-rail.png'))))
    controls = window.sidebar.workspace_controls
    entry = controls.entries[key][1]
    assert entry.property('dockMotion') == 'slide-in-left'
    launch = controls._rows[key][1]
    for button, size, width in ((entry, 24, 18), (launch, 20, 15)):
        assert button.iconSize().width() == size
        for scale in (1, 2):
            image = button.icon().pixmap(button.iconSize(), float(scale)).toImage()
            assert image == themed.pixmap(button.iconSize(), float(scale)).toImage()
            assert image.pixelColor(0, 0).alpha() == 0
            ink = [(x, y) for y in range(image.height()) for x in range(image.width())
                   if image.pixelColor(x, y).alpha() >= 80]
            xs, ys = zip(*ink)
            painted_width = max(xs) - min(xs) + 1
            assert painted_width >= width * scale, (size, scale, painted_width)
            assert max(ys) - min(ys) + 1 >= 6 * scale

    catalog = QImage(str(icons / 'icon.png'))
    assert catalog.size() == QSize(256, 256)
    assert catalog.allGray()
    assert catalog.pixelColor(0, 0).value() == 255
    assert catalog.pixelColor(74, 102).value() < 40
    colors = [catalog.pixelColor(x, y) for x in range(128, 248, 4) for y in range(70, 160, 4)]
    assert any(c.value() < 40 for c in colors)
    if evidence:
        assert entry.grab().save(str(evidence / 'rail-icon.png'))
        with patch('ddm.plugin_store_ui.PluginStorePage.open_catalog'):
            settings = PluginSettingsPage(window.plugins, window)
            try:
                settings.resize(760, 540)
                settings.show()
                QTest.qWait(60)
                card = settings._installed_cards['f1_play']
                shown = card.findChild(PluginStoreLogo).pixmap.toImage()
                assert not shown.isNull() and shown.allGray()
                assert card.grab().save(str(evidence / 'plugin-card.png'))
            finally:
                settings.hide()
                settings.deleteLater()
    return entry


def layout_signature(page):
    return (
        page.geometry(), page.picture_split.sizes(), page.body_split.sizes(),
        page.picture.isVisible(), page.settings_panel.isVisible(), page.chat_pane.isVisible(),
        page.send_console.isVisible(), tuple(widget.isHidden() for widget in page.add_controls),
    )


def check_floating_over_sidebar(window, match, tools, evidence):
    from importlib import import_module
    from PySide6.QtCore import QPoint, QPointF, QRectF
    from PySide6.QtGui import QImage, QWheelEvent
    from PySide6.QtTest import QTest

    frame = QImage(320, 180, QImage.Format_RGB32)
    frame.fill(Qt.red)
    floating = match.show_floating_crop(match.rows['102'], (0, 0, 1, 1), (1, frame))
    parent = floating.parentWidget()
    target = parent.mapFromGlobal(tools.live_tower.mapToGlobal(QPoint()))
    floating.fit_geometry(target.x() + 12, target.y() + 42, 180)
    # The host raises the active plugin page independently of its siblings.
    assert tools.context.show_workspace(match, manages_content=True)
    QTest.qWait(50)
    for point in (floating.rect().center(), floating.adjust_rect().center(),
                  floating.lock_rect().center(), floating.close_rect().center()):
        assert window.childAt(window.mapFromGlobal(floating.mapToGlobal(point))) is floating
        if QApplication.platformName() == 'windows':
            from ctypes import POINTER, WinDLL, byref
            from ctypes.wintypes import BOOL, HWND, POINT, UINT

            user32 = WinDLL('user32')
            user32.ChildWindowFromPointEx.argtypes = HWND, POINT, UINT
            user32.ChildWindowFromPointEx.restype = HWND
            user32.ScreenToClient.argtypes = HWND, POINTER(POINT)
            user32.ScreenToClient.restype = BOOL
            user32.ClientToScreen.argtypes = HWND, POINTER(POINT)
            user32.ClientToScreen.restype = BOOL
            window_point = floating.mapTo(window, point)
            pixel = window.devicePixelRatioF()
            hwnd = int(window.winId())
            screen = POINT(round(window_point.x() * pixel), round(window_point.y() * pixel))
            assert user32.ClientToScreen(hwnd, byref(screen))
            while True:
                local = POINT(screen.x, screen.y)
                assert user32.ScreenToClient(hwnd, byref(local))
                child = user32.ChildWindowFromPointEx(hwnd, local, 7)
                if not child or child == hwnd:
                    break
                hwnd = child
            assert hwnd == int(floating.effectiveWinId()), (hwnd, floating.effectiveWinId())

    if evidence:
        assert match.grab().save(str(evidence / 'floating-over-sidebar.png'))
    # Win32 routing is checked above. Send the gesture to that resolved widget.
    start = floating.rect().center()
    x = floating.x()
    QTest.mousePress(floating, Qt.LeftButton, pos=start)
    assert floating.drag is not None
    QTest.mouseMove(floating, start - QPoint(22, 0))
    QTest.mouseRelease(floating, Qt.LeftButton, pos=start)
    assert floating.x() < x and floating.drag is None
    width = floating.width()
    center = floating.rect().center()
    wheel = QWheelEvent(QPointF(center), QPointF(floating.mapToGlobal(center)), QPoint(), QPoint(0, 120),
                        Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
    floating.wheelEvent(wheel)
    assert wheel.isAccepted() and floating.width() > width
    QTest.mouseClick(floating, Qt.LeftButton, pos=floating.lock_rect().center())
    assert floating.lock_mode == 1
    QTest.mouseClick(floating, Qt.LeftButton, pos=floating.adjust_rect().center())
    row = match.rows['102']
    editor = row.crop_editor
    module = import_module(type(match).__module__.rsplit('.', 1)[0] + '.floating_control')
    picker = editor.findChild(module.CropSelections)
    picker.add_button.click()
    picker.canvas.crop = QRectF(.1, .2, .4, .3)
    picker.canvas.selection_ready = True
    picker.canvas.selection_finished.emit()
    picker.arrangement_toggle.click()
    assert picker.arrangements.isVisible()
    editor.accept()
    assert len(match.floating_crops[row.room_id]) == 2
    QTest.mouseClick(floating, Qt.LeftButton, pos=floating.close_rect().center())
    remaining, = match.floating_crops[row.room_id].values()
    assert remaining.crop == QRectF(.1, .2, .4, .3)
    remaining.close()
    assert row.room_id not in match.floating_crops


def check_main_presentation(match, adapter, check_gpu):
    from time import monotonic
    from types import SimpleNamespace
    from PySide6.QtGui import QImage
    from PySide6.QtTest import QTest

    main, iptv = match.rows['101'], match.rows['102']
    gpu, quick = match.d3d11_picture, match.quick_danmaku
    assert match.split_presentation and match.auxiliary_timer.isActive()
    assert match.canvas.limit_frame_damage
    with patch.object(match, '_picture_tick', wraps=match._picture_tick) as tick:
        assert wait_for(lambda: tick.called, 2)

    match.match_settings_button.click()
    dialog = match.match_settings
    renderer = getattr(dialog, 'picture_renderer', None)
    QTest.qWait(50)
    dialog.close()
    watched_workers = []

    def present_d3d11():
        image = QImage(320, 180, QImage.Format_ARGB32)
        image.fill(Qt.blue)

        def picture_at(stamp):
            return int(stamp * 60) / 60, image

        history = SimpleNamespace(frame_at=picture_at, bounds_at=lambda stamp: (stamp - 1., stamp + 1.))
        decoder = SimpleNamespace(history=history, picture_at=picture_at, fps=60)

        def present():
            clock = monotonic()
            shifts = {main.room_id: 0.}
            adapter.presentation._render_picture(match, None, (clock, shifts, shifts, clock, shifts))
            if gpu.worker is not None and gpu.worker not in watched_workers:
                watched_workers.append(gpu.worker)
            assert gpu.requested, [worker.error for worker in watched_workers]
            return gpu.diagnostics().get('presented', 0) >= 3

        match.render_timer.stop()
        match.auxiliary_timer.stop()
        match.match_timer.stop()
        try:
            with patch.object(main, 'decoder', decoder):
                assert wait_for(present, 8), [worker.error for worker in watched_workers]
            assert match.canvas.native_presenting and gpu.diagnostics()['backend'] == 'd3d11'
        finally:
            match.match_timer.start()
            adapter.presentation.start_rendering(match)

    previous_automatic = match.automatic.isChecked()
    try:
        if check_gpu:
            assert gpu is not None and gpu.available and renderer.isEnabled()
            assert quick is not None and match.video_danmaku._quick_layer is quick.layer
            renderer.setCurrentIndex(renderer.findData(True))
            present_d3d11()

        player = Mock(paused=False, state='playing', **{'playback_timing.return_value': (42., None),
                                                        'cached_seek_ranges.return_value': ()})
        platform = Mock(kind='m3u', **{'play_url.return_value': ('fixture', 250, 'm3u_live', {}),
                                      'room_quality_options.return_value': []})
        with (patch.object(iptv, 'platform', platform),
              patch.object(match.context, 'create_workspace_player', return_value=player)):
            match.select_main(iptv.room_id)
            assert not match.split_presentation and not match.auxiliary_timer.isActive()
            assert match.render_timer.isActive()
            if gpu is not None:
                assert gpu.worker is None and not renderer.isEnabled() and not gpu.shortcut.isEnabled()
            match.native_picture.start(iptv)
            assert match.native_picture.player is player and match.canvas.isHidden()
            assert wait_for(lambda: match.native_picture.position == 42., 2)
            if quick is not None:
                assert match.video_danmaku._quick_layer is None
            match.select_main(main.room_id)
            player.release.assert_called_once()

        assert match.split_presentation and match.auxiliary_timer.isActive()
        assert match.native_picture.player is None and match.canvas.isVisible()
        if check_gpu:
            assert renderer.isEnabled() and gpu.shortcut.isEnabled() and renderer.currentData() is True
            assert wait_for(lambda: match.video_danmaku._quick_layer is quick.layer, 2)
            present_d3d11()
            renderer.setCurrentIndex(renderer.findData(False))
            assert not gpu.requested and gpu.worker is None and not match.canvas.native_presenting
    finally:
        match.automatic.setChecked(previous_automatic)
        if gpu is not None:
            gpu.stop()
        for worker in watched_workers:
            worker.thread.join(5)
            assert not worker.thread.is_alive()


def check_iptv_crops(match, native_crops, clip, evidence):
    from concurrent.futures import Future
    from contextlib import nullcontext
    from PySide6.QtCore import QRectF
    from PySide6.QtTest import QTest

    main, iptv = match.rows['101'], match.rows['102']
    previous_automatic = match.automatic.isChecked()
    frame = {'format': 'bgr0', 'w': 320, 'h': 180, 'stride': 1280,
             'data': bytes((255, 0, 0, 0)) * (320 * 180)}

    def capture():
        future = Future()
        future.set_result(frame)
        return future

    fake_player = Mock(paused=False, state='playing', **{
        'playback_timing.return_value': (42., None), 'cached_seek_ranges.return_value': (),
        'request_video_frame.side_effect': capture})
    player_patch = (nullcontext() if clip else
                    patch.object(match.context, 'create_workspace_player', return_value=fake_player))
    platform = Mock(kind='m3u', **{
        'play_url.return_value': (str(clip.resolve()) if clip else 'fixture', 250, 'm3u_live', {}),
        'room_quality_options.return_value': []})
    with patch.object(iptv, 'platform', platform), player_patch:
        try:
            match.select_main(iptv.room_id)
            match.native_picture.start(iptv)
            player = match.native_picture.player
            assert player is not None and iptv.floating_button.isEnabled() and match.canvas.isHidden()
            if clip:
                player.player.loop_file = 'inf'
            assert wait_for(lambda: match.native_picture.position is not None, 8), iptv.video_text
            with patch.object(player, 'request_video_frame', wraps=player.request_video_frame) as request:
                QTest.qWait(180)
                assert request.call_count <= 1, 'Only the low-rate replay thumbnail needs an idle snapshot'
                iptv.floating_button.click()
                assert wait_for(lambda: iptv.crop_editor is not None, 5), iptv.video_text
                editor = iptv.crop_editor
                picker = editor.findChild(native_crops.floating.CropSelections)
                image = picker.canvas.frame[1]
                assert not image.isNull()
                assert any(image.pixel(x, y) & 0xFFFFFF
                           for x in range(0, image.width(), max(1, image.width() // 16))
                           for y in range(0, image.height(), max(1, image.height() // 16)))
                bridge = getattr(match, 'monitor_bridge', None)
                def crop_action(action, slot=0):
                    return bridge.dispatch(dict(command='crop_action', action=action,
                                                source=tuple(match.rows).index(iptv.room_id), slot=slot))
                if bridge is not None:
                    assert bridge.dispatch({'command': 'picture_state'})['sources'][1]['native']
                    assert wait_for(lambda: not picker.canvas.image_rect.isEmpty(), 2)
                    crop_action('draw')
                    crop_action('add')
                    crop_action('draw', 1)
                    crop_action('layout')
                else:
                    for slot, rect in enumerate((QRectF(.05, .12, .35, .4), QRectF(.55, .18, .35, .6))):
                        if slot:
                            picker.add_button.click()
                        picker.canvas.crop = rect
                        picker.canvas.selection_ready = True
                        picker.canvas.selection_finished.emit()
                    picker.arrangement_toggle.click()
                    picker.arrangements.buttons[16].click()
                assert picker.arrangements.isVisible()
                if evidence:
                    assert image.save(str(evidence / 'iptv-captured-frame.png'))
                    assert editor.grab().save(str(evidence / 'iptv-crop-selections.png'))
                if bridge is not None:
                    crop_action('apply')
                else:
                    editor.accept()
                first, second = match.floating_crops[iptv.room_id].values()
                assert first.input_frame[0] == second.input_frame[0]
                assert first.input_frame[1] is second.input_frame[1]
                assert not first.geometry().intersects(second.geometry())
                stamp = first.input_frame[0]
                assert wait_for(lambda: first.input_frame[0] > stamp and
                                first.input_frame[1] is second.input_frame[1], 5)
                if evidence:
                    assert first.grab().save(str(evidence / 'iptv-floating-crop.png'))
                iptv.paused = True
                match.native_picture.sync_controls()
                paused_stamp, calls = first.input_frame[0], request.call_count
                QTest.qWait(160)
                assert first.input_frame[0] == paused_stamp and request.call_count == calls
                second.recrop.emit()
                assert wait_for(lambda: iptv.crop_editor is not None, 5)
                iptv.crop_editor.reject()
                first.close()
                assert tuple(match.floating_crops[iptv.room_id].values()) == (second,)
                iptv.paused = False
                match.native_picture.sync_controls()
                assert wait_for(lambda: second.input_frame[0] > paused_stamp, 5)
                second.close()
                assert iptv.room_id not in match.floating_crops
                calls = request.call_count
                QTest.qWait(450)
                assert request.call_count - calls <= 1, 'Closing the last crop should stop high-rate capture'
            if not clip:
                late = Future()
                fake_player.request_video_frame.side_effect = lambda: late
                iptv.floating_button.click()
                assert native_crops.pending is late
                match.select_main(main.room_id)
                late.set_result(frame)
                assert native_crops.pending is None and iptv.crop_editor is None
        finally:
            match.select_main(main.room_id)
            match.automatic.setChecked(previous_automatic)


def check_live_tower(match, pane, clip, evidence):
    from importlib import import_module
    from time import sleep
    from PySide6.QtCore import QRectF
    from PySide6.QtWidgets import QDialog
    from PySide6.QtTest import QTest
    package = type(match).__module__.rsplit('.', 1)[0]
    media = import_module(package + '.media')
    presentation = import_module(package + '.presentation')
    decoder = media.Decoder('102')
    history = decoder.history
    history.set_origin(100.)
    import av
    with av.open(str(clip)) as container:
        stream = container.streams.video[0]
        history.codec = stream.codec_context.name, stream.codec_context.extradata
        history.video_size = stream.width, stream.height
        for packet in container.demux(stream):
            if packet.size:
                history.append_packet(packet)
            for frame in packet.decode():
                pts = float(frame.pts * frame.time_base)
                history.append(100. + pts, pts)
    presentation.stop_rendering(match)
    match.match_timer.stop()
    match.add_room('103')
    second = media.Decoder('103')
    try:
        with (patch.object(match.rows['102'], 'decoder', decoder),
              patch.object(match.rows['103'], 'decoder', second)):
            states = []
            target = 100.5
            def detected():
                match._configure_picture_budget()
                presentation._render_previews(match, None, (0., {}, {}, target, {'102': .25}))
                pane.tick()
                sleep(.025)
                state = pane.status.text()
                if not states or states[-1] != state:
                    states.append(state)
                return pane.cached is not None and not pane.view.image.isNull()
            if not wait_for(detected, 15):
                sample = pane.playback.sample
                if sample and evidence:
                    sample[1].save(str(evidence / 'peer-decoded.png'))
                raise AssertionError((states, pane.owner, pane.stamp, sample and sample[0], history.bounds()))
            assert pane.owner == ('102', decoder) and pane.current[0] == 100.75
            assert len(pane.cached[1]) == 22 and pane.view.image.height() > pane.view.image.width()
            assert decoder.pictures.active and decoder.pictures.byte_limit == 64 * 1024 * 1024
            assert not second.pictures.active

            match.rows['102'].paused = True
            target = 101.
            assert detected() and pane.current[0] == 100.75
            match.rows['102'].paused = False
            def advancing():
                return detected() and pane.current[0] == 101.25
            assert wait_for(advancing, 5)

            def at_playhead(stamp, delay):
                match.replay.delay = delay
                match.replay.states.clear()
                match.replay.observe(stamp, stamp, {'102': .25})
                def sample():
                    match._configure_picture_budget()
                    clock, shifts = match.replay.presentation(101., {'102': .25}, stamp + delay)
                    presentation._render_previews(match, None, (101., {'102': .25}, {}, clock, shifts))
                    pane.tick()
                    return pane.current and pane.current[0] == (stamp if delay else 101.) + .25
                assert wait_for(sample, 5)

            at_playhead(100.25, 6.)
            at_playhead(100.5, 9.)
            match.return_live()
            at_playhead(101., 0.)

            with patch.object(second, 'picture_at', return_value=(101.5, pane.current[1])) as picture_at:
                pane.source.setCurrentIndex(pane.source.findData('103'))
                pane.reset()
                pane.tick()
                presentation._render_previews(match, None, (0., {}, {}, 101., {'102': .25, '103': .5}))
                def switched():
                    pane.tick()
                    return pane.owner == ('103', second) and pane.current and pane.current[0] == 101.5
                assert wait_for(switched, 5)
                picture_at.assert_called_once_with(101.5, exact=True)
            pane.source.setCurrentIndex(pane.source.findData('102'))
            pane.reset()
            assert wait_for(advancing, 5)
            if evidence:
                assert match.grab().save(str(evidence / 'auto-telemetry.png'))
            original = pane.view.image.copy()
            pane.enhance.click()
            assert wait_for(lambda: detected() and pane.view.image != original, 5)
            pane.enhance.click()
            from PySide6.QtCore import QRect, QTimer
            from PySide6.QtWidgets import QDialogButtonBox
            from ddm.settings_window import SettingsTitleBar

            bounds = QRect()
            for row in pane.cached[1]:
                bounds = bounds.united(row)
            image = pane.current[1]
            bounds = bounds.intersected(image.rect())
            automatic = QRectF(bounds.x() / image.width(), bounds.y() / image.height(),
                               bounds.width() / image.width(), bounds.height() / image.height())
            adjusted = QRectF(automatic)
            adjusted.setBottom(adjusted.bottom() - automatic.height() * .23)
            opened = []
            chrome = []

            def edit(accept, record=False):
                dialog = pane.findChild(QDialog)
                canvas = next(widget for widget in dialog.findChildren(QWidget) if hasattr(widget, 'crop'))
                buttons = dialog.findChild(QDialogButtonBox)
                apply = buttons.button(QDialogButtonBox.Ok)
                cancel = buttons.button(QDialogButtonBox.Cancel)
                titlebar = dialog.findChild(SettingsTitleBar)
                chrome.append((bool(dialog.windowFlags() & Qt.FramelessWindowHint),
                               titlebar.breadcrumb.text() if titlebar else None,
                               (apply.objectName(), apply.text()), (cancel.objectName(), cancel.text())))
                opened.append((QRectF(canvas.crop), canvas.selection_ready, apply.isEnabled()))
                if record and evidence:
                    dialog.grab().save(str(evidence / 'prefilled-crop.png'))
                if accept:
                    canvas.crop = QRectF(adjusted)
                    apply.click()
                else:
                    cancel.click()

            QTimer.singleShot(50, lambda: edit(True, True))
            pane.pick.click()
            assert opened[-1] == (automatic, True, True), opened[-1]
            assert chrome[-1] == (True, '框选副路遥测面板', ('PrimaryButton', '确定'), ('IconButton', '取消'))
            assert pane.manual == adjusted and pane.auto.isEnabled()
            assert wait_for(lambda: detected() and '手动选区' in pane.status.text(), 5)
            assert pane.view.image.height() < original.height()
            QTimer.singleShot(50, lambda: edit(False))
            pane.pick.click()
            assert opened[-1] == (adjusted, True, True) and pane.manual == adjusted
            pane.auto.click()
            assert pane.manual is None and not pane.auto.isEnabled()
            assert wait_for(lambda: detected() and '22 行 · 自动识别' in pane.status.text(), 5)
            pane.hide()
            QTest.qWait(600)
            match._configure_picture_budget()
            assert not decoder.pictures.active and not decoder.pictures.images
            pane.show()
    finally:
        match.rows['102'].paused = False
        decoder.stop()
        second.stop()
        match.remove_room('103')
        pane.tick()
        match.match_timer.start()
        presentation.start_rendering(match)
    assert pane.view.image.isNull()


def check_offset_lock(match, tools, evidence):
    from importlib import import_module
    from math import isclose
    from types import SimpleNamespace

    engine = import_module(type(match).__module__.rsplit('.', 1)[0] + '.engine')
    main, peer = match.rows.values()
    lock = tools.native_alignment.offset_lock
    assert type(lock) is type(match.automatic) is type(match.compare)
    assert lock.text() == '锁定时间' and lock.styleSheet() == match.automatic.styleSheet()
    assert not lock.isChecked() and match.automatic.isChecked()
    match.automatic.click()
    assert lock.isHidden()
    match.automatic.click()
    assert lock.isVisible()
    if evidence:
        assert match.console_toolbar.grab().save(str(evidence / 'offset-lock-visible.png'))
    # Freeze the shifts currently being presented, even while an automatic
    # correction is moving toward a different target.
    played = {main.room_id: -5., peer.room_id: -7.237}
    match.alignment.lags[peer.room_id] = -2.5
    match.rendered_shifts = played.copy()
    match.shift_reference = main.room_id
    peer.match_confirmed = peer.awaiting_confirmation = True
    lock.click()
    assert lock.isChecked() and lock.isVisible()
    assert match.alignment.manual_locked and not match.alignment.automatic
    assert not match.automatic.isChecked() and not match.automatic.isEnabled()
    assert not peer.awaiting_confirmation
    assert all(isclose(match.shifts()[key], shift) for key, shift in played.items())
    if evidence:
        assert match.settings_panel.grab().save(str(evidence / 'offset-locked.png'))

    # A stale negative match and later cache loss cannot unlock the offset.
    match._matched(match.generation, {peer.room_id: engine.Match(None, 0., '两路画面不符')})
    with (patch.object(match, '_observe_buffer_exhaustion'),
          patch.object(peer, 'decoder', SimpleNamespace(history=SimpleNamespace(bounds_at=lambda _: None)))):
        match._update_sync_health(100., match.shifts())
        assert peer.mix_gain == 0 and lock.isChecked()
        peer.decoder.history.bounds_at = lambda _: (80., 110.)
        match._update_sync_health(100., match.shifts())
        assert peer.sync_state == '已同步'
    assert all(isclose(match.shifts()[key], shift) for key, shift in played.items())
    match.confirm_alignment(peer.room_id)
    assert lock.isChecked() and not match.automatic.isChecked()
    lock.click()
    assert match.automatic.isEnabled() and not match.automatic.isChecked()
    assert lock.isHidden()
    assert all(isclose(match.shifts()[key], shift) for key, shift in played.items())
    match.automatic.click()
    assert lock.isVisible() and not lock.isChecked() and match.alignment.automatic and not match.alignment.manual_locked


def check_long_secondary_delay(match):
    from importlib import import_module
    from math import isclose

    main, peer = match.rows.values()
    assert (main.delay.minimum(), main.delay.maximum()) == (-60, 60)
    assert (peer.delay.minimum(), peer.delay.maximum()) == (-60, 300)
    package = type(match).__module__.rsplit('.', 1)[0]
    cache = import_module(package + '.replay_cache')
    assert cache.cache_limits(min(cache.CACHE_MINUTES) * 60)[0] >= 420
    with (patch.object(main, 'platform', Mock(kind='m3u')),
          patch.object(match.native_picture, 'scene_time', return_value=1000.),
          patch.object(match.audio, 'clock', return_value=1000.),
          patch.object(match, 'show_comparison'),
          patch.object(match.native_picture, 'change_delay') as native_delay):
        match.automatic.setChecked(False)
        before = match.target_shifts()
        peer.delay.setValue(300)
        after = match.target_shifts()
        assert isclose(before[peer.room_id] - after[peer.room_id], 300.)
        assert after[main.room_id] == before[main.room_id]
        native_delay.assert_not_called()
        peer.delay.setValue(0)
    match.automatic.setChecked(True)


def check_ad_preview_audio(match, row):
    from math import isclose
    from PySide6.QtMultimedia import QMediaPlayer

    state = match.picture.state_control
    original_volume, original_audible = row.volume.value(), row.audible.isChecked()
    row.volume.setValue(42)
    row.audible.setChecked(True)
    source = {'url': 'https://media.invalid/preview.mp4', 'position': 0}
    if hasattr(row, 'ad_waiting'):
        match._information(row, row.decoder, {'ad_waiting': True, 'ad_media': source})
    else:
        state.set_ad_waiting(True)
        state.set_ad_media(source)
    preview = state.ad_preview
    try:
        # Exercise the actual preview output and console signals without a remote ad.
        with patch.object(QMediaPlayer, 'setSource'), patch.object(QMediaPlayer, 'play'):
            preview.button.click()
        assert preview.audio is not None
        assert not preview.audio.isMuted() and isclose(preview.audio.volume(), .42, abs_tol=.001)
        row.audible.click()
        assert match.picture.muted
        assert preview.audio.isMuted()
        row.audible.click()
        row.volume.setValue(18)
        assert not preview.audio.isMuted() and isclose(preview.audio.volume(), .18, abs_tol=.001)
    finally:
        if hasattr(row, 'ad_waiting'):
            match._information(row, row.decoder, {'ad_waiting': False})
        else:
            state.set_ad_waiting(False)
        row.volume.setValue(original_volume)
        row.audible.setChecked(original_audible)


def check_workspace(window, entry, match, evidence, suspended_tile, composer_type,
                    tower_clip=None, check_gpu=False, iptv_clip=None):
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QColor, QKeyEvent, QMouseEvent, QPixmap
    from PySide6.QtTest import QTest

    assert not match.running and match.settings_panel.isVisible() and match.chat_pane.isVisible()
    assert match.settings_panel.findChild(QWidget, 'MatchSyncFooter') is None
    original_settings = deepcopy(window.plugins.plugin_settings.get('match_sync', {}))
    with (patch.object(type(match), '_start_row', autospec=True) as start_row,
          patch.object(type(match.audio), 'start')):
        drag_card(window, '101', match)
        assert match.running and match.main.currentData() == '101'
        assert start_row.call_count == 1
        assert match.native_main is None and match.native_picture.player is None
        main = match.rows['101']
        with patch.object(main, 'platform', Mock(kind='m3u')):
            assert match.native_main is main
        drag_card(window, '102', match)
        assert match.main.currentData() == '101' and set(match.rows) == {'101', '102'}
        assert start_row.call_count == 2
        assert match.rows['102'].volume.isVisible()
        assert match.send_console.isVisible() and set(match.send_console.rows) == {'101', '102'}
        for composer in match.send_console.rows.values():
            assert type(composer) is composer_type
            assert composer.composer_bar.parentWidget() is composer

        if hasattr(match.picture.state_control, 'ad_preview'):
            check_ad_preview_audio(match, main)
        match.picture.danmaku_button.setChecked(True)
        assert match.picture.danmaku_button.isChecked()
        match.minimize_settings.click()
        assert match.settings_panel.isHidden() and match.running
        match.restore_settings.click()
        assert match.settings_panel.isVisible()
        match.minimize_chat.click()
        assert match.panel.isHidden() and match.running
        match.restore_chat.click()
        QTest.qWait(60)
        assert match.panel.isVisible()
        if evidence:
            assert match.grab().save(str(evidence / 'f1-with-sources.png'))

        plugin = next(plugin for plugin in window.plugins.plugins if plugin.context.name == 'f1_play')
        tools = plugin.tools
        check_long_secondary_delay(match)
        check_offset_lock(match, tools, evidence)
        assert match.race_event_alignment
        assert match.alignment_search_seconds == 300
        assert tools.toggle.parentWidget() is match.panel.header
        header = match.panel.header.layout()
        assert header.indexOf(tools.toggle) < header.indexOf(match.panel.count) < header.indexOf(match.minimize_chat)
        assert not tools.toggle.isChecked() and tools.toggle.isVisible()
        assert tools.toggle.accessibleName() == '展开遥测'
        assert tools.tower_pane.isHidden() and tools.divider.isHidden()
        assert not {'赛事工具', '排行', '车载视角'}.intersection(
            widget.text() for kind in (QLabel, QPushButton) for widget in match.chat_pane.findChildren(kind))
        tower = tools.live_tower
        assert not tower.clock.isActive()
        collapsed_height = match.panel.body.height()
        header_position = match.panel.header.mapToGlobal(match.panel.header.rect().topLeft())
        console_position = match.send_console.pos()
        if evidence:
            assert match.grab().save(str(evidence / 'tools-collapsed.png'))

        tools.toggle.setFocus(Qt.TabFocusReason)
        QTest.keyClick(tools.toggle, Qt.Key_Space)
        QTest.qWait(80)
        assert tower.isVisible() and tools.divider.isVisible() and tower.clock.isActive()
        # A non-activating Windows trial keeps the keyboard target on its
        # window while another application owns the desktop focus.
        assert window.focusWidget() is tools.toggle
        if window.isActiveWindow():
            assert tools.toggle.hasFocus()
        from ddm import theme
        trophy = tools.toggle.grab()
        pixels = trophy.toImage()
        accent = QColor(theme.ACCENT).rgb()
        margin = round(4 * trophy.devicePixelRatio())
        glyph = [(x, y) for y in range(margin, pixels.height() - margin)
                 for x in range(margin, pixels.width() - margin) if pixels.pixelColor(x, y).rgb() == accent]
        assert glyph
        for axis, length in enumerate((pixels.width(), pixels.height())):
            coords = [point[axis] for point in glyph]
            assert abs(min(coords) + max(coords) - (length - 1)) <= 2
        if evidence:
            assert trophy.save(str(evidence / 'trophy-keyboard-focus.png'))
        assert tools.toggle.accessibleName() == '收起遥测'
        assert match.panel.layout().indexOf(tools.tower_pane) == 1
        assert match.panel.header.geometry().bottom() < tools.tower_pane.y() < match.panel.body.y()
        assert match.panel.header.mapToGlobal(match.panel.header.rect().topLeft()) == header_position
        assert match.send_console.pos() == console_position
        assert match.panel.body.height() < collapsed_height, (collapsed_height, match.panel.body.height())
        assert all(button.text() == '' and button.toolTip() and button.accessibleName()
                   for button in (tower.pick, tower.zoom, tower.enhance, tower.auto))
        assert len({button.geometry().center().y() for button in (tower.pick, tower.zoom, tower.enhance, tower.auto)}) == 1
        with patch.object(match.rows['102'], 'platform', Mock(kind='douyin')):
            tower.sources()
            assert [tower.source.itemText(i) for i in range(tower.source.count())] == ['自动选择', '解说']
            assert tower.source.itemData(1, Qt.AccessibleTextRole) == '解说，抖音'
            tower.source.setCurrentIndex(1)
            tower.sources()
            assert tower.source.currentData() == '102'
            avatar = QPixmap(32, 32)
            avatar.fill(QColor('#a97aca'))
            with patch(f'{type(tower.source).__module__}.load_room_avatar', return_value=avatar) as avatar_loader:
                tower.source.showPopup()
                QTest.qWait(50)
                popup = tower.source.view().window().grab()
                avatar_loader.assert_any_call('102')
                if evidence:
                    assert popup.save(str(evidence / 'source-picker.png'))
                tower.source.hidePopup()
            tower.source.setCurrentIndex(0)
        starting_height = tools.tower_pane.height()
        QApplication.sendEvent(tools.divider, QKeyEvent(QEvent.KeyPress, Qt.Key_Down, Qt.ControlModifier))
        QTest.qWait(30)
        assert tools.share == 48 and tools.tower_pane.height() > starting_height, (
            tools.share, starting_height, tools.tower_pane.height(), match.panel.body.height(), match.panel.height())
        QApplication.sendEvent(tools.divider, QKeyEvent(QEvent.KeyPress, Qt.Key_Up, Qt.ControlModifier))
        QTest.qWait(30)
        assert tools.share == 45 and match.send_console.pos() == console_position
        point = QPointF(tools.divider.rect().center()) + QPointF(0, 45)
        drag = QMouseEvent(QEvent.MouseMove, point, tools.divider.mapToGlobal(point),
                           Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
        QApplication.sendEvent(tools.divider, drag)
        QTest.qWait(30)
        assert tools.share > 45 and tools.tower_pane.height() > starting_height
        tools.set_share(45)
        check_main_presentation(match, tools.presentation, check_gpu)
        check_iptv_crops(match, tools.native_crops, iptv_clip, evidence)
        check_floating_over_sidebar(window, match, tools, evidence)
        if tower_clip:
            check_live_tower(match, tower, tower_clip, evidence)
        if evidence:
            assert match.grab().save(str(evidence / 'trophy-open.png'))

        match.match_settings_button.click()
        dialog = match.match_settings
        QTest.qWait(80)
        selector = dialog.findChild(QComboBox, 'F1RightPaneDisplay')
        assert selector is not None and selector.currentData() == 'both'
        viewport = dialog.page.viewport()
        assert viewport.rect().contains(selector.mapTo(viewport, selector.rect().center()))
        assert [selector.itemText(index) for index in range(selector.count())] == [
            '遥测＋弹幕', '仅遥测', '仅弹幕']
        if evidence:
            assert dialog.grab().save(str(evidence / 'right-pane-settings.png'))
        selector.setCurrentIndex(selector.findData('telemetry'))
        QTest.qWait(60)
        assert match.panel.isVisible() and tower.isVisible()
        assert match.panel.header.isHidden() and match.panel.body.isHidden() and match.send_console.isHidden()
        assert tools.toggle.isHidden() and tools.divider.isHidden()
        assert window.plugins.plugin_settings['f1_play']['right_pane_display'] == 'telemetry'
        if evidence:
            assert match.grab().save(str(evidence / 'telemetry-only.png'))
        selector.setCurrentIndex(selector.findData('chat'))
        QTest.qWait(60)
        assert match.panel.header.isVisible() and match.panel.body.isVisible() and match.send_console.isVisible()
        assert tools.tower_pane.isHidden() and tools.toggle.isHidden() and not tower.clock.isActive()
        assert window.plugins.plugin_settings['f1_play']['right_pane_display'] == 'chat'
        if evidence:
            assert match.grab().save(str(evidence / 'chat-only.png'))
        selector.setCurrentIndex(selector.findData('both'))
        dialog.close()
        QTest.qWait(60)
        assert tools.toggle.isChecked() and tools.toggle.isVisible() and tower.isVisible()
        assert match.send_console.pos() == console_position
        assert window.plugins.plugin_settings['f1_play']['right_pane_display'] == 'both'
        tools.toggle.click()
        QTest.qWait(80)
        assert tools.tower_pane.isHidden() and tools.toggle.isVisible() and not tower.clock.isActive()
        assert match.panel.body.height() == collapsed_height
        assert match.panel.header.mapToGlobal(match.panel.header.rect().topLeft()) == header_position
        assert match.send_console.pos() == console_position

        with patch.object(window.stream_playback, 'start_tile') as start:
            QTest.mouseClick(entry, Qt.LeftButton)
            assert not window._match_sync_active
            assert start.call_count == 1 and start.call_args.args == (suspended_tile,)
        assert not match.running and not tower.isVisible() and window.wall.isVisible()
        assert 'rooms' in window.plugins.plugin_settings['f1_play']
        assert window.plugins.plugin_settings.get('match_sync', {}) == original_settings
        suspended_tile.set_room(None)
        entry.click()
        assert match.running and match.isVisible()
        match.close()


def wait_for(predicate, seconds):
    from time import monotonic
    from PySide6.QtTest import QTest

    deadline = monotonic() + seconds
    while monotonic() < deadline:
        if result := predicate():
            return result
        QTest.qWait(100)
    return None


def check_peer_outage(match, peer_id, player):
    from time import monotonic
    from threading import Event
    from PySide6.QtTest import QTest

    match.saved_rooms[peer_id] = {'audible': False}
    assert match._add_dragged(peer_id)
    row = match.rows[peer_id]
    decoder = row.decoder
    assert decoder is not None and wait_for(lambda: decoder.history.bounds(), 40), row.video_text
    def relative():
        shifts = match.target_shifts()
        return shifts[peer_id] - shifts[match.main.currentData()]
    before_shift = relative()
    row.delay.setValue(1.5)
    assert abs(relative() - before_shift + 1.5) < .1
    reconnect = Event()
    original = type(decoder)._resolve

    def interrupt(worker, attempt):
        if worker is decoder and not reconnect.is_set():
            raise OSError('Acceptance test: this peer connection is interrupted')
        return original(worker, attempt)

    first, _ = player.playback_timing()
    session = player.play_session
    started = monotonic()
    assert decoder.process is not None
    with patch.object(type(decoder), '_resolve', interrupt):
        decoder.process.terminate()
        positions = []
        while monotonic() - started < 15:
            QTest.qWait(250)
            position, _ = player.playback_timing()
            positions.append((round(monotonic() - started, 2), position))
        restored = monotonic()
        reconnect.set()
        assert wait_for(lambda: decoder.last_frame_received > restored, 35), row.video_text
    last = next(value for _, value in reversed(positions) if value is not None)
    gaps = []
    last_progress = 0
    previous = first
    for instant, position in positions:
        if position is not None and position > previous:
            gaps.append(instant - last_progress)
            last_progress, previous = instant, position
    gaps.append(positions[-1][0] - last_progress)
    advanced = last - first
    result = {'peer_offset_seconds': row.delay.value(), 'peer_shift_delta': round(relative() - before_shift, 2),
              'peer_resume_seconds': round(decoder.last_frame_received - restored, 2),
              'main_advanced_seconds_during_cut': round(advanced, 2),
              'main_longest_progress_gap': round(max(gaps), 2),
              'same_main_connection': player.play_session == session,
              'main_samples': positions}
    assert match.native_picture.player is player and row.delay.value() == 1.5
    assert result['same_main_connection'] and advanced >= 14 and max(gaps) < 1, result
    return result


def check_live(window, match, room_id, evidence, seconds, peer_id=None):
    from time import monotonic
    from PySide6.QtTest import QTest

    started = monotonic()
    match.saved_rooms[room_id] = {'audible': False}
    drag_card(window, room_id, match)
    row = match.rows[room_id]
    player = match.native_picture.player
    assert player is not None and row.decoder is None
    assert wait_for(lambda: row.actual_position is not None and player.state == 'playing', 45), row.video_text
    first = row.actual_position
    ready = monotonic()
    if evidence:
        player.player.screenshot_to_file(str(evidence / 'video-frame.png'), includes='video')
        assert match.grab().save(str(evidence / 'live-workspace.png'))
    samples = []
    while monotonic() - ready < seconds:
        QTest.qWait(250)
        samples.append({'time': round(monotonic() - ready, 2), 'position': row.actual_position,
                        'state': player.state, 'waiting': match.canvas.waiting})
    info = player.stream_info()
    result = {'startup_seconds': round(ready - started, 2), 'advanced_seconds': round(row.actual_position - first, 2),
              'duration': samples[-1]['time'], 'waiting_samples': sum(item['waiting'] for item in samples),
              'resolution': [info.get('video', {}).get(key) for key in ('w', 'h')], 'fps': info['fps'],
              'decoder': info['decoder']}
    assert result['advanced_seconds'] > 0
    match._pause_picture()
    assert player.paused
    ranges = player.cached_seek_ranges()
    position, _ = player.playback_timing()
    interval = next((span for span in ranges if span[0] <= position <= span[1]), None)
    result['seek_range'] = list(interval) if interval else None
    if interval and position - interval[0] >= 1:
        row.delay.setValue(1.)
        assert row.delay.value() == 1. and wait_for(lambda: abs(player.playback_timing()[0] - (position - 1.)) < .2, 5)
        result['main_offset_verified'] = True
    match._pause_picture()
    assert not player.paused
    if peer_id:
        result['peer'] = check_peer_outage(match, peer_id, player)
    match._reload_picture()
    assert match.native_picture.player is not None and match.native_picture.player is not player
    if evidence:
        (evidence / 'samples.json').write_text(json.dumps({'summary': result, 'samples': samples}), encoding='utf-8')
    print(json.dumps(result), flush=True)
    match.close()
    assert not match.running and window.wall.isVisible() and match.native_picture.player is None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', type=Path, required=True)
    parser.add_argument('--f1-archive', type=Path, help='Use the actual release ZIP')
    parser.add_argument('--match-archive', type=Path, required=True)
    parser.add_argument('--presenter-dir', type=Path, help='Verify and exercise this copy of the Windows D3D11 presenter')
    parser.add_argument('--live-source-file', type=Path)
    parser.add_argument('--iptv-clip', type=Path, help='Exercise the native IPTV player with a local media sample')
    parser.add_argument('--m3u-plugin', type=Path)
    parser.add_argument('--source-index', type=int, default=0)
    parser.add_argument('--seconds', type=int, default=30)
    parser.add_argument('--peer', help='Public Bilibili room ID for the live offset and outage check')
    parser.add_argument('--ui-evidence', type=Path)
    parser.add_argument('--tower-clip', type=Path, help='Recorded two-column telemetry fixture at 4 FPS')
    args = parser.parse_args()
    if args.live_source_file and (not args.m3u_plugin or args.seconds < 1):
        parser.error('Live sampling needs --m3u-plugin and a positive duration')

    sys.path.insert(0, str(args.host.resolve()))
    qt_errors = []
    previous_hook = sys.excepthook
    def record_error(error_type, error, traceback):
        qt_errors.append(error)
        if len(qt_errors) == 1:
            previous_hook(error_type, error, traceback)
    sys.excepthook = record_error
    os.environ['DDM_NO_SAVE'] = '1'
    os.environ.setdefault('QT_QPA_PLATFORM', 'windows' if args.live_source_file else 'offscreen')
    if args.presenter_dir:
        from zipfile import ZipFile

        assert os.environ['QT_QPA_PLATFORM'] == 'windows'
        with ZipFile(args.match_archive) as archive:
            for name in ('presenter.exe', 'mailbox.dll'):
                assert (args.presenter_dir / name).read_bytes() == archive.read(f'match_sync/native/d3d11/{name}')
        # Windows maps the DLL until process exit, so use a verified copy outside the temporary plugin directory.
        os.environ['DDM_MATCH_D3D11_DIR'] = str(args.presenter_dir.resolve())
    from shutil import copytree
    from PySide6.QtTest import QTest
    from ddm import config, images, plugins, theme
    from ddm.app import MainWindow

    evidence = args.ui_evidence
    if evidence:
        evidence.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as directory:
        config.DATA_ROOT = images.REPO = plugins.DEFAULT_PLUGINS_DIR = directory
        config.CONFIG_PATH = str(Path(directory) / 'config.json')
        installer = plugins.PluginManager(plugins_dir=directory, enabled=[])
        manifest = json.loads((ROOT / 'plugins/f1_play/plugin.json').read_text(encoding='utf-8'))
        candidate = args.f1_archive or ROOT / 'dist' / f'f1_play-{manifest["version"]}.zip'
        assert installer.install_zip(str(candidate.resolve())) == 'f1_play'
        assert installer.install_zip(str(args.match_archive.resolve())) == 'match_sync'
        enabled = ['f1_play', 'match_sync']
        room_id = None
        settings = {}
        if args.live_source_file:
            from hashlib import sha256

            copytree(args.m3u_plugin, Path(directory) / 'm3u_live',
                     ignore=lambda _path, names: {'__pycache__'} & set(names))
            enabled.append('m3u_live')
            address = args.live_source_file.read_text(encoding='utf-8-sig').splitlines()[args.source_index].strip()
            room_id = 'm3u:' + sha256(address.encode()).hexdigest()
            settings['m3u_live'] = {'channels': {room_id: {'name': 'CCTV-5+（验收源）', 'url': address}}}
            rooms = [{'room_id': room_id, 'uname': 'CCTV-5+（验收源）', 'platform': 'm3u'}]
        else:
            rooms = [{'room_id': str(number), 'uname': label}
                     for number, label in ((101, '主画面'), (102, '解说'), (103, '车载'))]
        app = QApplication([])
        app.setStyleSheet(theme.qss())
        state = {'plugins_enabled': enabled, 'plugins': settings,
                 'settings': {'auto_update': False, 'close_behavior': 'exit'}}
        with (patch.object(MainWindow, '_restore_platform_accounts'),
              patch.object(MainWindow, 'refresh_account'),
              patch.object(MainWindow, 'load_room_avatars'),
              patch.object(MainWindow, 'refresh_status'),
              patch.object(MainWindow, '_check_startup_update')):
            window = MainWindow(rooms, [], layout_id='1x1', state=state)
            try:
                assert not window.plugins.skipped, window.plugins.skipped
                window.setAttribute(Qt.WA_ShowWithoutActivating)
                window.resize(1440, 900)
                window.show()
                if app.platformName() == 'offscreen':
                    # Keep both video drop targets inside the 800×800 virtual screen.
                    window.move(-550, 0)
                QTest.qWait(100)
                entry = check_entry_icon(window, directory, evidence)
                if not args.live_source_file:
                    provider = next(plugin for plugin in window.plugins.plugins
                                    if plugin.context.name == 'match_sync')
                    provider.open_viewer({})
                    QTest.qWait(100)
                    assert not hasattr(provider.viewer, 'native_picture')
                    assert provider.viewer.settings_panel.findChild(QWidget, 'MatchSyncFooter') is None
                    assert provider.viewer.findChild(QWidget, 'F1OffsetLock') is None
                    reference = layout_signature(provider.viewer)
                    if evidence:
                        assert provider.viewer.grab().save(str(evidence / 'match-sync.png'))
                    assert provider.viewer.add_room('101')
                    stock_composer = provider.viewer.send_console.rows['101']
                    composer_type = type(stock_composer)
                    assert stock_composer.composer_bar.parentWidget() is stock_composer
                    provider.viewer.remove_room('101')
                    assert not provider.viewer.send_console.rows
                    provider.viewer.close()
                    provider.viewer.deleteLater()
                    provider.viewer = None
                    QTest.qWait(100)
                    suspended_tile = window.wall.tiles[0]
                    suspended_tile.set_room({'room_id': '101', 'uname': '主画面', 'live': True})
                    player = Mock()
                    window.players[suspended_tile] = player
                entry.click()
                assert window.plugins._workspace_pages.active is not None, 'F1 Play did not open the workspace'
                owner, page, _ = window.plugins._workspace_pages.active
                assert owner == 'f1_play' and page.isVisible() and window.wall.isHidden()
                QTest.qWait(100)
                if args.live_source_file:
                    assert window.plugins.platform_for(room_id).room_info(room_id).uname == 'CCTV-5+（验收源）'
                    check_live(window, page, room_id, evidence, args.seconds, args.peer)
                else:
                    assert layout_signature(page) == reference
                    if evidence:
                        assert page.grab().save(str(evidence / 'f1-play.png'))
                    assert window._match_sync_active and suspended_tile not in window.players
                    player.release.assert_called_once()
                    check_mask(window, page, directory)
                    window.settings['skin_background'] = ''
                    window.refresh_skin()
                    check_workspace(window, entry, page, evidence, suspended_tile, composer_type, args.tower_clip,
                                    check_gpu=args.presenter_dir is not None, iptv_clip=args.iptv_clip)
                    window.plugins.unload()
                    assert window.wall.isVisible()
            finally:
                window.close()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.DeferredDelete)
    sys.excepthook = previous_hook
    assert not qt_errors, (len(qt_errors), qt_errors[0])
    print('PASS: F1 Play workspace and selected live playback checks', flush=True)


if __name__ == '__main__':
    main()
