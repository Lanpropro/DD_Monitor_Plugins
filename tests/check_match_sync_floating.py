"""Source-resolution crops, app-wide movement, sizing and source lifecycle; offline."""
import argparse
from importlib import import_module
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch


def check_selection(app, module, source):
    from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt
    from PySide6.QtGui import QMouseEvent, QWheelEvent

    canvas = module.Canvas(selecting=True)
    canvas.setAttribute(Qt.WA_DontShowOnScreen)
    canvas.resize(960, 640)  # Include letterboxing in coordinate checks.
    canvas.set_frame((1, source))
    canvas.show()
    app.processEvents()

    def position(x, y):
        area = canvas.image_rect
        return QPoint(round(area.x() + x * area.width()), round(area.y() + y * area.height()))

    def drag(start, end):
        # Native QTest.mouseMove moves the shared desktop pointer. Deliver local
        # gestures directly so user/parallel-window movement cannot interleave.
        for kind, point, button, buttons in ((QEvent.MouseButtonPress, start, Qt.LeftButton, Qt.LeftButton),
                                             (QEvent.MouseMove, end, Qt.NoButton, Qt.LeftButton),
                                             (QEvent.MouseButtonRelease, end, Qt.LeftButton, Qt.NoButton)):
            app.sendEvent(canvas, QMouseEvent(kind, QPointF(point), QPointF(canvas.mapToGlobal(point)),
                                              button, buttons, Qt.NoModifier))

    try:
        drag(position(.2, .2), position(.6, .6))
        original = QRectF(canvas.crop)
        drag(position(.4, .4), position(.45, .45))
        assert abs(canvas.crop.width() - original.width()) < .003, 'Dragging inside must move, not replace, the selection'
        assert abs(canvas.crop.x() - .25) < .003
        for start, end in (((.25, .45), (.2, .45)), ((.65, .45), (.7, .45)),
                           ((.45, .25), (.45, .2)), ((.45, .65), (.45, .7))):
            drag(position(*start), position(*end))
        assert abs(canvas.crop.x() - .2) < .003 and abs(canvas.crop.width() - .5) < .003
        assert abs(canvas.crop.y() - .2) < .003 and abs(canvas.crop.height() - .5) < .003
        for start, end in (((.2, .2), (.15, .15)), ((.7, .15), (.75, .1)),
                           ((.15, .7), (.1, .75)), ((.75, .75), (.8, .8))):
            drag(position(*start), position(*end))
        assert abs(canvas.crop.x() - .1) < .003 and abs(canvas.crop.width() - .7) < .003
        original = QRectF(canvas.crop)
        drag(position(.9, .9), position(.95, .95))
        assert canvas.crop == original, 'Outside drags must not discard the selection'
        drag(position(.4, .4), position(-1, -1))
        assert canvas.crop.topLeft() == QPointF(0, 0)
        assert abs(canvas.crop.width() - original.width()) < .003
        drag(position(0, .35), position(.9, .35))
        assert canvas.crop.width() > 0 and canvas.crop.right() <= 1, 'An edge cannot cross its opposite edge'
        canvas.reset_selection()
        assert canvas.crop == QRectF(0, 0, 1, 1)
        drag(position(.7, .7), position(.3, .3))
        assert abs(canvas.crop.x() - .3) < .003 and abs(canvas.crop.width() - .4) < .003, 'Reset allows an explicit new selection'
        point = position(.4, .4)
        before = canvas._point(QPointF(point))
        selection = QRectF(canvas.crop)
        wheel = QWheelEvent(QPointF(point), QPointF(canvas.mapToGlobal(point)), QPoint(), QPoint(0, 240),
                            Qt.NoButton, Qt.ControlModifier, Qt.NoScrollPhase, False)
        app.sendEvent(canvas, wheel)
        canvas.repaint()
        assert canvas.selection_zoom > 1 and canvas.crop == selection
        after = canvas._point(QPointF(point))
        assert abs(before.x() - after.x()) < .0001 and abs(before.y() - after.y()) < .0001, 'Zoom must keep the source pixel under the cursor'
        original_pan = QPointF(canvas.selection_pan)
        for modifiers, delta in ((Qt.NoModifier, QPointF(0, 60)), (Qt.ShiftModifier, QPointF(60, 0))):
            pan = QWheelEvent(QPointF(point), QPointF(canvas.mapToGlobal(point)), QPoint(), QPoint(0, 120),
                              Qt.NoButton, modifiers, Qt.NoScrollPhase, False)
            old_pan = QPointF(canvas.selection_pan)
            app.sendEvent(canvas, pan)
            canvas.repaint()
            assert canvas.selection_pan == old_pan + delta, 'Wheel must pan vertically; Shift+wheel horizontally'
            assert canvas.crop == selection and canvas.selection_zoom > 1, 'Panning only changes the view'
        assert canvas.selection_pan != original_pan
        right = position(.7, .5)
        drag(right, right + QPoint(12, 0))
        assert abs(canvas.crop.right() - (.7 + 12 / canvas.image_rect.width())) < .003, 'Zoomed edge edits must map back to source coordinates'
        canvas.reset_selection()
        assert canvas.selection_zoom == 1 and canvas.selection_pan == QPointF()
    finally:
        canvas.close()
        canvas.deleteLater()
        app.processEvents()


def check_camera(viewer, row, module):
    from time import monotonic, sleep
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QColor
    from plugins.match_sync import autocrop
    from plugins.match_sync.camera_tracking import CameraTracker

    first = viewer.floating_crops[row.room_id][0]
    dialog = viewer.choose_crop(row, floating=True)
    picker = dialog.findChild(module.floating_control.CropSelections)
    picker.add_button.click()
    picker.camera.click()
    picker.buttons[0].click()
    assert not picker.camera.isChecked() and not picker.camera.isEnabled()
    picker.buttons[1].click()
    assert picker.camera.isChecked() and picker.camera.isEnabled()
    dialog.accept()
    auto = viewer.floating_crops[row.room_id][1]
    assert auto.camera.hint and first.camera is None
    assert auto.grab().toImage().pixelColor(12, 40) != QColor('red'), 'Never expose the full game while searching'
    assert CameraTracker('douyu:6657').inset_only and CameraTracker('douyu:6979222').inset_only
    assert not auto.camera.inset_only
    stamp = 10.

    def batch(rect):
        nonlocal stamp
        with patch.object(autocrop, 'available', return_value=True), \
                patch.object(autocrop, 'detect', return_value=(rect, 1. if rect else 0.)) as detect:
            for _ in range(3):
                stamp += .15
                auto.camera.next_check = 0.
                viewer.render_floating_crops(stamp, {row.room_id: 0.})
            end = monotonic() + 3.
            while auto.camera.job is not None and monotonic() < end:
                sleep(.005)
                viewer.render_floating_crops(stamp, {row.room_id: 0.})
            assert auto.camera.job is None and detect.call_count == 1
            assert len(detect.call_args.args[0]) == 3

    left = (0., .2, .25, .25)
    right = (.75, .2, .25, .25)
    batch(left)
    assert not auto.camera.hint and auto.crop == QRectF(*left)
    batch(right)
    assert auto.camera.hint and auto.crop == QRectF(*left)
    batch(right)
    assert not auto.camera.hint and auto.crop == QRectF(*right)
    batch(None)
    assert not auto.camera.hint
    batch(None)
    assert auto.camera.hint
    batch(right)
    assert not auto.camera.hint
    dialog = viewer.choose_crop(row, floating=True, current=1)
    picker = dialog.findChild(module.floating_control.CropSelections)
    picker.use_full_frame()
    assert not picker.camera.isChecked()
    dialog.reject()
    assert auto.camera is not None, 'Cancellation must preserve tracking'
    dialog = viewer.choose_crop(row, floating=True, current=1)
    picker = dialog.findChild(module.floating_control.CropSelections)
    picker.canvas.crop = QRectF(*left)
    picker.canvas.selection_finished.emit()
    dialog.accept()
    assert auto.camera is None and auto.crop == QRectF(*left)
    assert first.crop == QRectF(.5, .5, .5, .5)
    auto.close()


def check(app, host, module, output=None):
    from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, Qt
    from PySide6.QtGui import QColor, QEnterEvent, QImage, QPainter, QPixmap, QWheelEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QDialog, QDialogButtonBox, QPushButton, QWidget
    from ddm import plugins
    host.settings, host.rooms = {}, []
    host.resize(1400, 900)
    host.show()
    with tempfile.TemporaryDirectory() as directory:
        manager = plugins.PluginManager(window=host, plugins_dir=directory)
        viewer = module.Viewer(plugins.PluginContext(manager, 'floating_check'), {})
        viewer.setWindowFlags(Qt.Widget)
        viewer.setParent(host)
        viewer.setGeometry(250, 0, 950, 700)
        viewer.show()
        viewer.embedded = True
        try:
            viewer.add_room('1', {'alias': 'Main'})
            viewer.add_room('2', {'alias': 'Camera'})
            row = viewer.rows['2']
            avatar = QPixmap(48, 48)
            avatar.fill(QColor('magenta'))
            row.avatar.set_pixmap_image(avatar)
            source = QImage(1920, 1080, QImage.Format_RGB32)
            source.fill(QColor('red'))
            painter = QPainter(source)
            painter.fillRect(960, 540, 960, 540, QColor('lime'))
            painter.end()
            check_selection(app, module, source)
            requests = []
            reader = SimpleNamespace(configure=lambda *args, **kwargs: requests.append(kwargs['active']))
            decoder = SimpleNamespace(picture_at=lambda stamp, exact=False: (stamp, source), pictures=reader,
                                      history=SimpleNamespace(frame_at=lambda stamp: (stamp, source),
                                                              bounds_at=lambda stamp: (stamp - 1, stamp + 1)),
                                      analysis_size=(320, 180), fps=30)
            row.decoder = decoder
            original_crop = row.crop
            def select_region(dialog):
                selecting = dialog.findChild(module.Canvas)
                assert selecting.selecting and '悬浮画面' in dialog.windowTitle()
                dialog.setAttribute(Qt.WA_DontShowOnScreen)
                dialog.show()
                app.processEvents()
                buttons = dialog.findChild(QDialogButtonBox)
                reset = next(button for button in dialog.findChildren(QPushButton) if button.text() == '使用整个画面')
                confirm = buttons.button(QDialogButtonBox.Ok)
                cancel = buttons.button(QDialogButtonBox.Cancel)
                assert dialog.windowFlags() & Qt.FramelessWindowHint
                assert dialog.titlebar.breadcrumb.text() == dialog.windowTitle()
                assert dialog.titlebar.close_button.accessibleName() == '关闭画中画选区'
                assert [button.objectName() for button in (reset, confirm, cancel)] == ['IconButton', 'PrimaryButton', 'IconButton']
                picker = dialog.findChild(module.floating_control.CropSelections)
                assert picker.add_button.accessibleName() == '新增画中画'
                assert picker.remove_button.accessibleName() == '删除当前选区'
                assert picker.buttons[0].objectName() == picker.arrangement_toggle.objectName() == 'PickerTab'
                centers = [button.mapTo(dialog, button.rect().center()).y() for button in (reset, confirm, cancel)]
                assert max(centers) - min(centers) <= 1, 'All crop actions belong on the same row'
                gap = confirm.mapTo(dialog, QPoint()).x() - reset.mapTo(dialog, reset.rect().topRight()).x()
                assert 0 <= gap <= 24, 'Keep full-frame, confirm and cancel adjacent'
                selecting.crop = QRectF(.5, .5, .5, .5)
                selecting.selection_ready = True
                if output:
                    output.parent.mkdir(parents=True, exist_ok=True)
                    dialog.grab().save(str(output.with_name('selection.png')))
                return QDialog.Accepted
            dialog = viewer.choose_crop(row, floating=True)
            assert dialog.isVisible() and not dialog.isModal() and app.activeModalWidget() is None
            assert viewer.choose_crop(row, floating=True) is dialog
            previous = row.volume.value()
            QTest.keyClick(row.volume, Qt.Key_Right if previous < 100 else Qt.Key_Left)
            assert row.audio_controls[2] != previous and dialog.isVisible()
            row.volume.setValue(previous)
            assert not viewer.floating_crops
            dialog.done(select_region(dialog))
            app.sendPostedEvents(None, QEvent.DeferredDelete)
            assert not any(d.findChild(module.floating_control.CropSelections)
                           for d in viewer.findChildren(QDialog)), 'Finished selectors must release their frame and timer'
            assert row.room_id in viewer.floating_crops and row.crop == original_crop
            from PySide6.QtWidgets import QAbstractButton
            region_button = next(button for button in row.findChildren(QAbstractButton)
                                 if button.accessibleName() == '选择对照区域')
            region_button.click()
            region = row.region_editor
            assert region.isVisible() and not region.isModal() and app.activeModalWidget() is None
            region_button.click()
            assert row.region_editor is region
            previous = row.volume.value()
            QTest.keyClick(row.volume, Qt.Key_Right if previous < 100 else Qt.Key_Left)
            assert row.audio_controls[2] != previous and region.isVisible()
            row.volume.setValue(previous)
            selected = QRectF(.2, .3, .35, .25)
            region.findChild(module.Canvas).crop = selected
            assert row.crop == original_crop
            region.findChild(QDialogButtonBox).button(QDialogButtonBox.Cancel).click()
            assert row.region_editor is None and row.crop == original_crop
            region_button.click()
            region = row.region_editor
            region.findChild(module.Canvas).crop = selected
            region.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
            assert row.region_editor is None and row.crop == selected.getRect()
            assert viewer.compare.isChecked() and viewer.comparison_panel.zoom.isChecked()
            row.crop = original_crop
            viewer.compare.setChecked(False)
            app.sendPostedEvents(None, QEvent.DeferredDelete)
            check_camera(viewer, row, module)
            floating = viewer.show_floating_crop(row, (.5, .5, .5, .5), (1, source))
            QTest.qWait(30)
            assert floating.parentWidget() is host and floating.window() is host
            assert not floating.testAttribute(Qt.WA_TranslucentBackground)
            assert not floating.testAttribute(Qt.WA_NoSystemBackground), 'Moving crops require background restoration'
            assert floating.image.size() == source.size(), 'Do not crop an already downscaled tile screenshot'
            assert floating.grab().toImage().pixelColor(floating.width() // 2, floating.height() // 2) == QColor('lime')
            app.sendEvent(floating, QEvent(QEvent.Leave))
            assert not floating.tools_visible
            assert floating.grab().toImage().pixelColor(floating.width() // 2, 2) == QColor('lime'), 'The image must fill the former header space'
            assert floating.mask().isEmpty(), 'Do not use an integer region mask for rounded video'
            ratio = floating.devicePixelRatioF()
            rounded = QImage(round(floating.width() * ratio), round(floating.height() * ratio), QImage.Format_ARGB32_Premultiplied)
            rounded.setDevicePixelRatio(ratio)
            rounded.fill(Qt.transparent)
            painting = QPainter(rounded)
            floating.paint_picture(painting)
            painting.end()
            assert rounded.pixelColor(0, 0).alpha() == 0
            assert any(0 < rounded.pixelColor(x, y).alpha() < 255 for x in range(20) for y in range(20)), 'Rounded corners need fractional alpha coverage'
            edge = rounded.width() - 1
            assert rounded.pixelColor(edge, rounded.height() // 2) == QColor('lime'), 'Source pixels must reach the right edge without a black strip'
            app.sendEvent(floating, QEnterEvent(QPointF(20, 20), QPointF(20, 20), QPointF(20, 20)))
            assert floating.tools_visible and floating.close_rect().top() > 0
            ratio = floating.devicePixelRatioF()
            hover_image = floating.grab().toImage()
            assert hover_image.pixelColor(round(20 * ratio), round(20 * ratio)) == QColor('magenta'), 'Show only the source broadcaster avatar'
            assert hover_image.pixelColor(round(48 * ratio), round(20 * ratio)) == QColor('lime'), 'Do not leave a title label behind the avatar'
            assert row.crop == original_crop, 'Floating crop must not modify comparison or alignment'
            start = floating.pos()
            QTest.mousePress(floating, Qt.LeftButton, pos=QPoint(40, 40))
            QTest.mouseMove(floating, QPoint(40, 40) + QPoint(600, 300))
            QTest.mouseRelease(floating, Qt.LeftButton, pos=QPoint(40, 40))
            assert floating.x() > start.x() + 400, 'Move beyond the main picture and its grid'
            floating.fit_geometry(5, 5, 320)
            width = floating.width()
            wheel = QWheelEvent(QPointF(80, 80), QPointF(floating.mapToGlobal(QPoint(80, 80))),
                                QPoint(), QPoint(0, 120), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
            app.sendEvent(floating, wheel)
            assert floating.width() > width
            corner = floating.rect().bottomRight() - QPoint(4, 4)
            QTest.mousePress(floating, Qt.LeftButton, pos=corner)
            QTest.mouseMove(floating, corner + QPoint(80, 40))
            QTest.mouseRelease(floating, Qt.LeftButton, pos=corner)
            assert floating.width() > width * 1.2
            assert abs(floating.width() / floating.height() - 16 / 9) < .02
            for dx, dy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
                floating.fit_geometry(400, 300, 320)
                original = floating.geometry()
                corner = QPoint(4 if dx < 0 else floating.width() - 4, 4 if dy < 0 else floating.height() - 4)
                point = floating.mapTo(host, corner)
                QTest.mousePress(host.windowHandle(), Qt.LeftButton, pos=point)
                QTest.mouseMove(host.windowHandle(), point + QPoint(dx * 80, dy * 45))
                QTest.mouseRelease(host.windowHandle(), Qt.LeftButton, pos=point + QPoint(dx * 80, dy * 45))
                assert floating.width() > original.width() + 60, f'Corner {dx, dy} must resize'
                anchor = lambda rect: QPoint(rect.x() if dx > 0 else rect.x() + rect.width(),
                                             rect.y() if dy > 0 else rect.y() + rect.height())
                assert (anchor(floating.geometry()) - anchor(original)).manhattanLength() <= 1, 'Keep the opposite corner fixed'
                point = floating.mapTo(host, QPoint(4 if dx < 0 else floating.width() - 4,
                                                    4 if dy < 0 else floating.height() - 4))
                QTest.mousePress(host.windowHandle(), Qt.LeftButton, pos=point)
                QTest.mouseMove(host.windowHandle(), point - QPoint(dx * 60, dy * 34))
                QTest.mouseRelease(host.windowHandle(), Qt.LeftButton, pos=point - QPoint(dx * 60, dy * 34))
                assert floating.width() < original.width() + 40, f'Corner {dx, dy} must shrink'
                assert (anchor(floating.geometry()) - anchor(original)).manhattanLength() <= 1
            adjusted = []
            def adjust_region(dialog):
                selecting = dialog.findChild(module.Canvas)
                assert selecting.crop == floating.crop and selecting.selection_ready, 'Reopen the existing editable crop'
                selecting.crop = QRectF(.4, .4, .5, .5)
                adjusted.append(True)
                return QDialog.Accepted
            QTest.mouseClick(floating, Qt.LeftButton, pos=floating.adjust_rect().center())
            row.crop_editor.done(adjust_region(row.crop_editor))
            assert adjusted and floating.crop == QRectF(.4, .4, .5, .5)
            assert row.crop == original_crop, 'Fine tuning must not change alignment/comparison crops'
            def cancel_adjustment(dialog):
                dialog.findChild(module.Canvas).crop = QRectF(0, 0, 1, 1)
                return QDialog.Rejected
            QTest.mouseClick(floating, Qt.LeftButton, pos=floating.adjust_rect().center())
            row.crop_editor.done(cancel_adjustment(row.crop_editor))
            assert floating.crop == QRectF(.4, .4, .5, .5), 'Cancel must preserve the applied crop'
            floating.fit_geometry(10, 10, 400)
            anchor = floating.mapTo(host, floating.rect().bottomRight() - QPoint(4, 4))
            QTest.mousePress(host.windowHandle(), Qt.LeftButton, pos=anchor)
            QTest.mouseMove(host.windowHandle(), anchor + QPoint(106, -60))
            before_crossing = floating.width()
            QTest.mouseMove(host.windowHandle(), anchor + QPoint(108, -60))
            assert abs(floating.width() - before_crossing) <= 3, 'Crossing axis dominance must not jump from shrinking to growing'
            QTest.mouseRelease(host.windowHandle(), Qt.LeftButton, pos=anchor + QPoint(108, -60))
            QTest.mouseClick(floating, Qt.LeftButton, pos=floating.lock_rect().center())
            assert floating.lock_mode == 1
            assert floating.picture_widget is viewer.picture
            floating.tools_visible = True
            icon = floating.grab().toImage()
            ratio = floating.devicePixelRatioF()
            area = floating.lock_rect()
            points = [(x / ratio, y / ratio) for y in range(round(area.top() * ratio), round((area.bottom() + 1) * ratio))
                      for x in range(round(area.left() * ratio), round((area.right() + 1) * ratio))
                      if min(icon.pixelColor(x, y).getRgb()[:3]) > 140]
            assert points
            assert abs(sum(x for x, _y in points) / len(points) - (area.x() + area.width() / 2)) <= 1
            assert abs(sum(y for _x, y in points) / len(points) - (area.y() + area.height() / 2)) <= 1
            expected_bounds = QRect(viewer.picture.mapTo(host, QPoint()), viewer.picture.size()).intersected(host.rect())
            assert floating.movement_bounds() == expected_bounds, 'Lock to the entire tile, including its controls and letterboxing'
            floating.fit_geometry(-500, -500, 300)
            assert floating.movement_bounds().contains(floating.geometry()), 'Picture-locked crop stays in the main canvas'
            QTest.mouseClick(floating, Qt.LeftButton, pos=floating.lock_rect().center())
            assert floating.lock_mode == 2
            locked = floating.geometry()
            QTest.mousePress(floating, Qt.LeftButton, pos=QPoint(40, 40))
            QTest.mouseMove(floating, QPoint(120, 100))
            QTest.mouseRelease(floating, Qt.LeftButton, pos=QPoint(120, 100))
            wheel = QWheelEvent(QPointF(40, 40), QPointF(floating.mapToGlobal(QPoint(40, 40))),
                                QPoint(), QPoint(0, 120), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
            app.sendEvent(floating, wheel)
            assert floating.geometry() == locked, 'Position lock prevents dragging and wheel resize'
            for point in (QPoint(4, 4), QPoint(floating.width() - 4, 4),
                          QPoint(4, floating.height() - 4), floating.rect().bottomRight() - QPoint(4, 4)):
                QTest.mousePress(floating, Qt.LeftButton, pos=point)
                QTest.mouseMove(floating, point + QPoint(20, 20))
                QTest.mouseRelease(floating, Qt.LeftButton, pos=point + QPoint(20, 20))
                assert floating.geometry() == locked, 'Position lock must cover every corner'
            QTest.mouseClick(floating, Qt.LeftButton, pos=floating.lock_rect().center())
            assert floating.lock_mode == 0
            viewer.render_floating_crops(100, {'1': 0, '2': -4})
            assert floating.frame_key == 96, 'Use the displayed source timeline, including replay shifts'
            viewer._configure_picture_budget()
            assert requests[-1] is True, 'Hidden secondary source must retain native RGB decoding while floated'
            row.paused = True
            viewer.render_floating_crops(101, {'2': -4})
            assert floating.frame_key == 96
            viewer.render_floating_crops(102, {'1': 0})
            assert floating.image.isNull(), 'Do not show a stale live picture when historical source is unavailable'
            row.paused = False
            viewer.render_floating_crops(100, {'2': -4})
            dialog = QDialog(host)
            dialog.resize(1000, 650)
            dialog.show()
            viewer.reparent_floating_crops(dialog)
            assert floating.parentWidget() is dialog
            viewer.reparent_floating_crops(host)
            dialog.close()
            floating.fit_geometry(800, 500, 280)
            preferred = floating.geometry()
            host.resize(700, 450)
            app.processEvents()
            host.resize(1400, 900)
            app.processEvents()
            assert (floating.pos() - preferred.topLeft()).manhattanLength() <= 2
            assert abs(floating.width() - preferred.width()) <= 1, 'A shrink/grow cycle must restore the placed crop'
            host.resize(450, 300)
            QTest.qWait(20)
            assert host.rect().contains(floating.geometry()), 'Keep the crop accessible after app resizing'
            host.resize(1400, 900)
            for index in range(12):
                floating.fit_geometry(40 + index * 8, 40 + index * 4, 240 + (index % 3) * 75)
                moving = source.copy()
                painting = QPainter(moving)
                painting.fillRect(1000 + index * 30, 600, 80, 120, QColor('blue'))
                painting.end()
                floating.set_frame((1000 + index, moving))
                app.processEvents()
            # A stalled/paused background has no set_frame call to erase old crops.
            # Observe direct repaint requests; grab() would force painting and hide the bug.
            canvas_area = QRect(viewer.canvas.mapTo(host, QPoint()), viewer.canvas.size())
            floating.fit_geometry(canvas_area.x() + 20, canvas_area.y() + 20, 180)
            app.processEvents()
            unchanged = viewer.canvas.frame_key
            with patch.object(viewer.canvas, 'repaint', wraps=viewer.canvas.repaint) as repaint:
                old = floating.geometry()
                floating.fit_geometry(old.x() + 90, old.y() + 30, old.width())
                assert repaint.call_count > 0, 'Repaint the exposed opaque video surface without a new source frame'
                for call in repaint.call_args_list:
                    assert viewer.canvas.rect().contains(call.args[0])
                assert viewer.canvas.frame_key == unchanged
            with patch.object(viewer.canvas, 'repaint', wraps=viewer.canvas.repaint) as repaint:
                floating.drag = (QPoint(), floating.geometry(), None)
                for index in range(100):
                    floating.fit_geometry(canvas_area.x() + 20 + index, canvas_area.y() + 20, 180)
                assert repaint.call_count == 0, 'Mouse bursts must not synchronously repaint the video for each event'
                assert viewer.crop_repaint_timer.isActive()
                floating.drag = None
                floating.gesture_finished.emit()
                assert repaint.call_count == 1, 'Release flushes all exposed areas in one repaint'
                assert not viewer.crop_repaint_regions and not viewer.crop_repaint_timer.isActive()
                floating.drag = (QPoint(), floating.geometry(), None)
                floating.fit_geometry(floating.x() + 10, floating.y(), floating.width())
                QTest.qWait(35)
                assert repaint.call_count == 2, 'A stalled background is restored during dragging, not only on release'
                floating.drag = None
                floating.gesture_finished.emit()
            with patch.object(viewer.canvas, 'repaint', wraps=viewer.canvas.repaint) as repaint:
                floating.hide()
                assert repaint.call_count > 0, 'Hiding/closing must also restore the background'
                floating.show()
            before_move = floating.pos()
            position = floating.mapTo(host, QPoint(40, 40))
            assert host.childAt(position) is floating
            QTest.mousePress(host.windowHandle(), Qt.LeftButton, pos=position)
            QTest.mouseMove(host.windowHandle(), position + QPoint(90, 45))
            QTest.mouseRelease(host.windowHandle(), Qt.LeftButton, pos=position + QPoint(90, 45))
            assert floating.pos() == before_move + QPoint(90, 45), 'Resize/frame updates must preserve hit-tested dragging'
            if output:
                output.parent.mkdir(parents=True, exist_ok=True)
                app.sendEvent(floating, QEnterEvent(QPointF(20, 20), QPointF(20, 20), QPointF(20, 20)))
                host.grab().save(str(output))
                app.sendEvent(floating, QEvent(QEvent.Leave))
                host.grab().save(str(output.with_name(output.stem + '-clean.png')))
            with patch.object(viewer, '_stop_row', side_effect=lambda item: setattr(item, 'decoder', None)):
                viewer.remove_room('2')
            assert not viewer.floating_crops
            other = viewer.show_floating_crop(viewer.rows['1'], (0, 0, .5, .5), (1, source))
            position = other.mapTo(host, other.close_rect().center())
            assert host.childAt(position) is other
            QTest.mouseClick(host.windowHandle(), Qt.LeftButton, pos=position)
            assert not viewer.floating_crops
            main = viewer.rows['1']
            viewer.canvas.set_frame((1, source))
            first_crop = viewer.show_floating_crop(main, (0, 0, .3, .3), (1, source))
            def add_second(dialog):
                picker = dialog.findChild(module.floating_control.CropSelections)
                canvas = dialog.findChild(module.Canvas)
                dialog.setAttribute(Qt.WA_DontShowOnScreen)
                dialog.show()
                app.processEvents()
                first_color = canvas.selection_color
                picker.add_button.click()
                assert picker.active == 1 and not canvas.selection_ready
                assert canvas.selection_color != first_color
                assert canvas.other_selections == ((first_crop.crop, first_color),)
                app.processEvents()
                picker.bar.activate()
                assert picker.buttons[0].x() < picker.buttons[1].x()
                canvas.crop = QRectF(.5, .5, .4, .4)
                canvas.selection_ready = True
                canvas.selection_finished.emit()
                picker.buttons[0].click()
                canvas.crop = QRectF(.1, 0, .3, .3)
                picker.buttons[1].click()
                assert canvas.crop == QRectF(.5, .5, .4, .4)
                assert canvas.other_selections[0][0] == QRectF(.1, 0, .3, .3)
                picker.add_button.click()
                picker.use_full_frame()
                assert len(picker.rects) == 3
                picker.remove_button.click()
                assert len(picker.rects) == 2 and picker.active == 1
                assert picker.arrangements is None
                assert not picker.arrangement_toggle.isChecked()
                picker.arrangement_toggle.click()
                assert not picker.arrangements.isHidden()
                picker.arrangements.buttons[16].click()
                if output:
                    app.processEvents()
                    dialog.grab().save(str(output.with_name('selection-composition.png')))
                    module.theme.apply('light')
                    app.processEvents()
                    dialog.grab().save(str(output.with_name('selection-composition-light.png')))
                    module.theme.apply('dark')
                return QDialog.Accepted
            dialog = viewer.choose_crop(main, floating=True)
            dialog.done(add_second(dialog))
            first, second = viewer.floating_crops['1'].values()
            assert first is first_crop and second.crop == QRectF(.5, .5, .4, .4)
            assert first.crop == QRectF(.1, 0, .3, .3)
            assert first.geometry().right() < second.geometry().left()
            assert abs(first.y() - second.y()) <= 1
            original_geometry = first.geometry(), second.geometry()
            def add_without_layout(dialog):
                picker = dialog.findChild(module.floating_control.CropSelections)
                assert picker.arrangements is None and not picker.arrangement_toggle.isChecked()
                picker.add_button.click()
                picker.use_full_frame()
                return QDialog.Accepted
            dialog = viewer.choose_crop(main, floating=True)
            dialog.done(add_without_layout(dialog))
            assert (first.geometry(), second.geometry()) == original_geometry
            third = viewer.floating_crops['1'][2]
            assert third.crop == QRectF(0, 0, 1, 1)
            def delete_new(dialog):
                picker = dialog.findChild(module.floating_control.CropSelections)
                picker.buttons[2].click()
                picker.remove_button.click()
                return QDialog.Accepted
            dialog = viewer.choose_crop(main, floating=True)
            dialog.done(delete_new(dialog))
            assert list(viewer.all_floating_crops()) == [first, second]
            def remove_first(dialog):
                picker = dialog.findChild(module.floating_control.CropSelections)
                picker.remove_button.click()
                dialog.titlebar.close_button.click()
                assert dialog.result() == QDialog.Rejected
            dialog = viewer.choose_crop(main, floating=True)
            remove_first(dialog)
            assert list(viewer.all_floating_crops()) == [first, second], 'Cancel keeps saved crops'
            stale = viewer.choose_crop(main, floating=True)
            first.close()
            stale.accept()
            assert main.crop_editor is None
            assert list(viewer.all_floating_crops()) == [second]
            stale = viewer.choose_crop(main, floating=True)
            main.decoder = object()
            stale.findChild(module.floating_control.CropSelections).use_full_frame()
            stale.accept()
            main.decoder = None
            assert list(viewer.all_floating_crops()) == [second] and second.crop == QRectF(.5, .5, .4, .4)
            viewer.choose_crop(main, floating=True)
            viewer.stop()
            assert not viewer.floating_crops and main.crop_editor is None
            return {'passed': True, 'source_resolution': '1920x1080', 'app_wide_drag': True,
                    'automatic_camera': True, 'multiple_crops_per_room': True, 'independent_close': True,
                    'wheel_corner_resize': True, 'four_corner_resize': True, 'editable_selection': True,
                    'inline_actions': True, 'fine_tune_button': True, 'replay_source_time': True,
                    'resize_placement_restored': True, 'cursor_zoom': True, 'burst_repaints_100_to_1': True, 'network_requests': 0}
        finally:
            row.decoder = None
            viewer.embedded = False
            viewer.close()
            viewer.deleteLater()
            app.processEvents()


def check_native_input(app, module):
    """Check the Windows hit target after moving over the player's native children."""
    import ctypes
    from ctypes import wintypes

    from PySide6.QtCore import QEvent, QPoint, Qt
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QMainWindow, QWidget
    from ddm import plugins

    # This is the same attribute the desktop host sets before QApplication.
    assert app.testAttribute(Qt.AA_DontCreateNativeWidgetSiblings)
    hit_test = ctypes.windll.user32.ChildWindowFromPointEx
    hit_test.argtypes = (wintypes.HWND, wintypes.POINT, wintypes.UINT)
    hit_test.restype = wintypes.HWND
    window_region = ctypes.windll.user32.GetWindowRgn
    window_region.argtypes = (wintypes.HWND, wintypes.HRGN)
    create_region = ctypes.windll.gdi32.CreateRectRgn
    create_region.argtypes = (ctypes.c_int,) * 4
    create_region.restype = wintypes.HRGN
    point_in_region = ctypes.windll.gdi32.PtInRegion
    point_in_region.argtypes = (wintypes.HRGN, ctypes.c_int, ctypes.c_int)
    delete_region = ctypes.windll.gdi32.DeleteObject
    delete_region.argtypes = (wintypes.HGDIOBJ,)
    host = QMainWindow()
    host.settings, host.rooms = {'windowed_transparent_controls': True}, []
    host.setAttribute(Qt.WA_ShowWithoutActivating)
    host.setWindowFlag(Qt.Tool)
    host.resize(1200, 820)
    host.move(app.primaryScreen().geometry().topLeft() - QPoint(2400, 2100))
    root = QWidget()
    host.setCentralWidget(root)
    content = QWidget(root)
    content.setGeometry(180, 0, 1020, 820)
    with tempfile.TemporaryDirectory() as directory:
        manager = plugins.PluginManager(window=host, plugins_dir=directory)
        viewer = module.Viewer(plugins.PluginContext(manager, 'floating_native_input'), {})
        viewer.embed(content)
        try:
            viewer.add_room('1', {'alias': 'Fixture'})
            viewer.show()
            host.show()
            app.processEvents()
            frame = QImage(640, 360, QImage.Format_RGB32)
            frame.fill(Qt.red)
            crop = viewer.show_floating_crop(viewer.rows['1'], (0, 0, 1, 1), (1, frame))
            crop.fit_geometry(10, 40, 160)
            app.processEvents()

            def drag(surface, start, target):
                release = surface.mapToGlobal(target)
                QTest.mousePress(surface, Qt.LeftButton, pos=start)
                assert crop.drag is not None, 'The crop must receive the press'
                QTest.mouseMove(surface, target)
                QTest.mouseRelease(surface, Qt.LeftButton, pos=surface.mapFromGlobal(release))
                app.processEvents()
                assert crop.drag is None

            def hit_crop():
                point = crop.mapTo(root, crop.rect().center())
                ratio = root.devicePixelRatioF()
                native_point = wintypes.POINT(round(point.x() * ratio), round(point.y() * ratio))
                assert root.childAt(point) is crop
                target = hit_test(int(root.winId()), native_point, 7)
                assert QWidget.find(target or 0) is crop, 'Windows must route pointer input to the moved crop'

            picture_center = viewer.picture.mapTo(host, viewer.picture.rect().center())
            first = crop.pos()
            # A native crop receives the gesture through its own window. For a
            # non-native crop the Qt backing widget handles the initial press.
            if crop.windowHandle() is None:
                drag(host.windowHandle(), crop.mapTo(host, crop.rect().center()), picture_center)
            else:
                drag(crop.windowHandle(), crop.rect().center(), crop.mapFrom(host, picture_center))
            assert crop.x() > first.x() + 200
            hit_crop()
            content.raise_()
            app.processEvents()
            hit_crop()
            cover = QWidget(root)
            cover.setAttribute(Qt.WA_NativeWindow)
            cover.setGeometry(crop.geometry())
            cover.show()
            app.processEvents()
            hit_crop()
            app.sendEvent(crop, QEvent(QEvent.Leave))
            assert not crop.tools_visible
            QTest.mouseMove(crop.windowHandle(), crop.rect().center() + QPoint(1, 1))
            assert crop.tools_visible, 'Moving the pointer over the crop must show its tools again'
            second = crop.pos()
            center = crop.rect().center()
            drag(crop.windowHandle(), center, center + QPoint(74, 52))
            assert (crop.pos() - second - QPoint(74, 52)).manhattanLength() <= 2, (crop.pos(), second)
            hit_crop()
            image = crop.grab().toImage()
            assert image.pixelColor(image.rect().center()) == QColor('red'), 'The moved crop still paints its source'

            bar = viewer.picture.bottom
            assert bar.isWindow() and bar.windowed_overlay and bar.controls_exposed()
            covered = QPoint(bar.width() // 2, bar.height() // 2)
            exposed = QPoint(3 * bar.width() // 4, covered.y())
            assert bar.mask().contains(covered) and bar.mask().contains(exposed)
            center = root.mapFromGlobal(bar.mapToGlobal(covered))
            crop.fit_geometry(center.x() - 80, center.y() - 45, 160)
            app.processEvents()
            assert crop.mask().contains(crop.mapFromGlobal(bar.mapToGlobal(covered)))
            assert not bar.mask().contains(covered), 'The native playback bar must leave a hole for the crop'
            assert bar.mask().contains(exposed), 'Controls outside the crop must stay visible and clickable'
            native_region = create_region(0, 0, 0, 0)
            try:
                assert window_region(int(bar.winId()), native_region)
                scale = bar.devicePixelRatioF()
                assert not point_in_region(native_region, round(covered.x() * scale), round(covered.y() * scale))
                assert point_in_region(native_region, round(exposed.x() * scale), round(exposed.y() * scale))
            finally:
                delete_region(native_region)
            hit_crop()
            bar.sync_windowed_visibility()
            assert not bar.mask().contains(covered), 'A relayout must keep the overlap clipped'
            crop.move(crop.x(), crop.y() - 120)
            app.processEvents()
            assert bar.mask().contains(covered), 'Moving the crop away must restore the bar'
            crop.fit_geometry(center.x() - 80, center.y() - 45, 160)
            app.processEvents()
            assert not bar.mask().contains(covered)
            crop.close()
            app.processEvents()
            assert bar.mask().contains(covered), 'Closing the last crop must restore the bar'
        finally:
            viewer.close()
            host.close()
            app.processEvents()
    return {'passed': True, 'native_hit_after_both_drags': True, 'hover_tools_return': True,
            'stays_above_restacks_and_new_siblings': True, 'clips_native_playback_bar': True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', type=Path, required=True)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--native-input', action='store_true', help='Check real Windows child-window hit testing')
    args = parser.parse_args()
    sys.path[:0] = [str(args.host), str(Path(__file__).resolve().parents[1])]
    os.environ['QT_QPA_PLATFORM'] = 'windows' if args.native_input else 'offscreen'
    os.environ['DDM_NO_SAVE'] = '1'
    from PySide6.QtWidgets import QApplication, QWidget
    from plugins.match_sync import viewer as module
    if args.native_input:
        from PySide6.QtCore import Qt
        QApplication.setAttribute(Qt.AA_DontCreateNativeWidgetSiblings)
    app = QApplication([])
    module.theme.apply('dark')
    print(check_native_input(app, module) if args.native_input else check(app, QWidget(), module, args.output))


if __name__ == '__main__':
    main()
