"""Fixed two-room round trip for the temporary live_trial viewer."""
from time import monotonic

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QDialogButtonBox, QWidget


def install(window, page, main, peer, drag_card):
    bridge = page.monitor_bridge
    ordinary_dispatch = bridge.server.dispatch
    result = {'pending': False, 'started': False}

    def sidebar_keys():
        return tuple(item.room['room_id'] for item in window.sidebar.items())

    def exercise():
        rows = (main, peer)
        sidebar = sidebar_keys()
        original_comparison = page.compare.isChecked()
        original_zoom = page.comparison_panel.zoom.isChecked()
        preferences = {key: page.rows[key].preferences() for key in rows}
        seqs = []
        visible = {item['button'] for item in bridge.buttons.inventory() if item['enabled']}
        row = page.rows[main]
        region, = (button for button in row.findChildren(QAbstractButton)
                   if getattr(button, 'kind', None) == 'region' and button.accessibleName() == '选择对照区域')
        named = {'main_row_main': row.main_button, 'peer_row_main': page.rows[peer].main_button,
                 'region': region, 'remove': row.remove_button}
        result['buttons'] = {name: dict(id=bridge.buttons.identify(btn)[0],
                                       initially_listed=bridge.buttons.identify(btn)[0] in visible)
                             for name, btn in named.items()}

        def click(name):
            result['stage'] = name
            timing = bridge.buttons.click(named[name])
            seqs.append(timing['sequence'])
            result[name + '_click'] = timing

        try:
            click('region')
            deadline = monotonic() + 4
            while row.region_editor is None and monotonic() < deadline:
                yield
            result['region_dialog_opened'] = row.region_editor is not None
            if row.region_editor is not None:
                editor = row.region_editor
                canvas = next(w for w in editor.findChildren(QWidget) if getattr(w, 'selecting', False))
                rect = canvas.image_rect
                if not rect.isEmpty():
                    start = rect.topLeft().toPoint()
                    start += QPoint(round(rect.width() * .12), round(rect.height() * .13))
                    end = start + QPoint(round(rect.width() * .32), round(rect.height() * .47))
                    QTest.mousePress(canvas, Qt.LeftButton, pos=start)
                    QTest.mouseMove(canvas, end)
                    QTest.mouseRelease(canvas, Qt.LeftButton, pos=end)
                    box = editor.findChild(QDialogButtonBox)
                    if canvas.selection_ready:
                        bridge.buttons.click(box.button(QDialogButtonBox.Ok))
                if row.region_editor is not None:
                    row.region_editor.reject()
                original = tuple(preferences[main]['crop'])
                result['region_committed'] = tuple(row.crop) != original
                first = None
                deadline = monotonic() + 4
                while result['region_committed'] and monotonic() < deadline:
                    card = page.comparison_panel.cards.get(main)
                    frame = card[2].frame_key if card is not None and card[2].isVisible() else None
                    if frame is not None:
                        if first is not None and frame > first:
                            result['region_preview_advanced'] = True
                            break
                        first = frame
                    yield
                row.crop = original
            yield
            click('peer_row_main')
            result['peer_became_main'] = page.main.currentData() == peer
            yield
            click('main_row_main')
            result['native_became_main'] = page.main.currentData() == main
            yield
            page.saved_rooms[main] = dict(preferences[main])
            click('remove')
            result['removed_only_workspace_row'] = tuple(page.rows) == (peer,) and sidebar_keys() == sidebar
            yield
        finally:
            # Always repair the fixture, including after a partial callback failure.
            if main not in page.rows:
                result['stage'] = 'readd_by_sidebar'
                try:
                    drag_card(window, main, page)
                    result['readded_by_sidebar'] = main in page.rows
                finally:
                    if main not in page.rows:
                        page.undo_remove_room()
            if set(page.rows) == set(rows):
                if tuple(page.rows) != rows:
                    page.reorder_room(main, peer, False)
                if page.main.currentData() != main:
                    page.select_main(main)
                page.dismiss_removal_notice()
                for key in rows:
                    if page.rows[key].delay.value() != preferences[key]['delay']:
                        page.rows[key].delay.setValue(preferences[key]['delay'])
                if page.compare.isChecked() != original_comparison:
                    page.compare.click()
                page.comparison_panel.zoom.setChecked(original_zoom)
            result['restored_order_and_master'] = tuple(page.rows) == rows and page.main.currentData() == main
            result['sidebar_unchanged'] = sidebar_keys() == sidebar
        if not result['restored_order_and_master']:
            raise ValueError('Trial sources not restored')

        first_main = first_peer = None
        result['stage'] = 'wait_for_two_playing_sources'
        native_advances = peer_advances = False
        start = monotonic()
        while monotonic() - start < 40 and not (native_advances and peer_advances):
            native = page.native_picture
            stamp = native.position if native.player is not None and native.player.state == 'playing' else None
            if stamp is not None:
                native_advances |= first_main is not None and stamp > first_main
                first_main = stamp
            card = page.comparison_panel.cards.get(peer)
            stamp = card[2].frame_key if card is not None and card[2].isVisible() else None
            if stamp is not None:
                peer_advances |= first_peer is not None and stamp > first_peer
                first_peer = stamp
            yield
        result.update(native_playback_advanced=native_advances, peer_picture_advanced=peer_advances,
                      recovery_s=round(monotonic()-start, 3),
                      timings=[dict(event) for event in bridge.buttons.rows if event['sequence'] in seqs])

    def dispatch(request):
        if request == {'command': 'trial_row_buttons_result'}:
            return dict(result)
        if request != {'command': 'trial_row_buttons'}:
            return ordinary_dispatch(request)
        if (result['started'] or not page.isVisible() or not page.running
                or tuple(page.rows) != (main, peer) or page.native_main is not page.rows[main]
                or page.multi_recorder is not None or page.floating_crops or page.replay.active
                or any(row.paused or row.crop_editor or row.region_editor for row in page.rows.values())):
            raise ValueError('Expected a fresh, idle two-room trial')
        result.update(pending=True, started=True)
        steps = exercise()

        def advance():
            try:
                next(steps)
            except StopIteration:
                result['pending'] = False
            except Exception as error:
                result.update(pending=False, error=type(error).__name__)
            else:
                QTimer.singleShot(160, page, advance)

        QTimer.singleShot(0, page, advance)
        return dict(result)

    bridge.server.dispatch = dispatch
