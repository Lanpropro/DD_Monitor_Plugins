"""Exercise the sidebar and two live WebSocket sessions over loopback, without account access."""
import argparse
import asyncio
import os
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch

from aiohttp.test_utils import TestServer


async def check(app, window, module, output=None):
    from PySide6.QtCore import QPoint, Qt, QTimer
    from PySide6.QtWidgets import QApplication, QHBoxLayout, QLineEdit, QMenu, QPushButton, QWidget
    from PySide6.QtTest import QTest
    from PySide6.QtGui import QImage, QPainter, QPixmap, QRegion
    from plugins.match_sync import watch_bubbles
    from plugins.match_sync.watch_profile import sidebar_profile
    from ddm import plugins
    from ddm.plugin_controls import TileControl
    from plugins.match_sync.watch_room_server import make_app
    from plugins.match_sync.watch_room_match import LiveMatch
    from plugins.match_sync.watch_party_link import RoomLink

    public = []

    class Composer(TileControl):
        def __init__(self, context):
            parent = QWidget(context.parent)
            box = QHBoxLayout(parent)
            editor = QLineEdit(parent)
            box.addWidget(editor)
            box.addWidget(QPushButton('发送'))
            editor.returnPressed.connect(lambda: public.append(editor.text()))
            super().__init__(parent, minimum_width=80)

        def focus_input(self):
            return True

    async def wait(condition):
        stop = time.monotonic() + 5
        while not condition():
            assert time.monotonic() < stop, 'Timed out waiting for room event'
            app.processEvents()
            await asyncio.sleep(.02)
        app.processEvents()

    # This UI fixture has no video. Suppress empty-frame measurements from the
    # start so an in-flight response cannot overwrite its controlled lock epoch.
    with tempfile.TemporaryDirectory() as directory, patch.object(LiveMatch, 'observe', return_value=None):
        window.settings, window.rooms = {}, []
        manager = plugins.PluginManager(window=window, plugins_dir=directory)
        manager.register_tile_control('fixture', 'send', Composer)
        viewer = module.Viewer(plugins.PluginContext(manager, 'watch_chat_ui'), {})
        viewer.setAttribute(Qt.WA_DontShowOnScreen)
        viewer.resize(1550, 940)
        viewer.show()
        viewer.add_room('11', {'alias': '主直播间'})
        viewer.add_room('22', {'alias': '副直播间'})
        viewer.panel.add_event({'uname': '观众', 'text': '直播间里的弹幕'})
        QTest.qWait(60)
        room, chat, console = viewer.watch_room, viewer.room_chat, viewer.send_console
        assert chat.card is None and viewer.panel.isVisible() and not chat.room.isVisible()
        assert console.checked_rooms() == ['11']
        draft = console.active_editor()
        draft.setText('平台草稿')
        async with TestServer(make_app(), host='127.0.0.1') as server:
            endpoint = str(server.make_url('/live')).replace('http:', 'ws:')
            link = RoomLink(None, lambda msg: room.received.emit(link, msg), endpoint)
            link.mode = 'local'
            link.profile = dict(platform='bilibili', id='10001', nickname='阿澄')
            room.link = link
            link.worker.start()
            peer_events = []
            peer = None
            try:
                await wait(lambda: chat.ready and room.side == 0)
                peer = RoomLink(link.code, peer_events.append, endpoint)
                icon = QPixmap(str(Path(__file__).resolve().parents[1] / 'plugins/match_sync/icon.png'))
                user = SimpleNamespace(platform='bilibili', uid='20002', uname='小宇',
                                       avatar=SimpleNamespace(pixmap=lambda: icon))
                sidebar = SimpleNamespace(account_row=user)
                peer.profile = sidebar_profile(SimpleNamespace(context=SimpleNamespace(window=SimpleNamespace(sidebar=sidebar))))
                peer.worker.start()
                await wait(lambda: peer.chat_supported and len(room.members) == 2
                           and all(m['profile'].get('nickname') for m in room.members))
                assert peer.send_chat('刚刚那一波好精彩！')
                await wait(lambda: chat.messages.count() == 1)
                assert chat.unread == 1 and '直播间里的弹幕' in viewer.panel.body.toPlainText()
                assert chat.tabs.isVisible() and chat.tabs.currentIndex() == 0
                assert '1' in chat.tabs.tabText(1)
                assert chat.bubbles.isVisible() and chat.bubbles.parent() is viewer.panel
                assert chat.bubbles.width() < viewer.panel.width() * .75
                def check_header(tabs, minimize):
                    assert abs(tabs.geometry().center().y() - minimize.geometry().center().y()) <= 1
                    assert tabs.geometry().right() < minimize.geometry().left()
                    assert tabs.tabRect(0).right() < tabs.tabRect(1).left()
                    assert tabs.tabRect(1).right() < tabs.width()
                    assert tabs.tabRect(0).height() == tabs.tabRect(1).height()
                check_header(chat.tabs, viewer.minimize_chat)
                check_header(console.console_tabs, console.minimize)
                assert not console.console_tabs.tabIcon(1).isNull()

                def bounds(age):
                    widget = chat.bubbles
                    image = QImage(widget.size(), QImage.Format_ARGB32_Premultiplied)
                    image.fill(Qt.transparent)
                    painter = QPainter(image)
                    with patch.object(watch_bubbles, 'monotonic', return_value=widget.pending[0][0] + age):
                        widget.render(painter, QPoint(), QRegion(), QWidget.DrawChildren)
                    painter.end()
                    points = [(x, y, image.pixelColor(x, y).alpha()) for x in range(0, widget.width(), 3)
                              for y in range(0, widget.height(), 3) if image.pixelColor(x, y).alpha() > 0]
                    return min(y for x, y, a in points), min(x for x, y, a in points), max(a for x, y, a in points)
                chat.bubbles.animate = True
                start, middle, end = (bounds(t) for t in (.3, 1.8, 3.65))
                assert start[0] > middle[0] > end[0] and end[2] < middle[2], (start, middle, end)
                assert start[1] > 10, start
                assert chat.bubbles.testAttribute(Qt.WA_TransparentForMouseEvents)
                assert not chat.bubbles.pending[0][3].isNull()
                assert chat.bubbles.pending[0][4] == '刚刚那一波好精彩！'
                QTest.qWait(300)
                if output:
                    output.mkdir(parents=True, exist_ok=True)
                    viewer.chat_pane.grab().save(str(output / 'unread.png'))
                assert '小宇' in chat.messages.item(0).data(Qt.AccessibleTextRole)
                assert '20002' in chat.messages.item(0).data(Qt.AccessibleTextRole)
                assert console.rooms.item(0) is chat.card and console.rooms.count() == 3
                QTest.mouseClick(console.rooms.viewport(), Qt.LeftButton,
                                 pos=console.rooms.visualItemRect(chat.card).center())
                QTest.qWait(30)
                assert chat.selected() and chat.room.isVisible() and viewer.panel.isHidden()
                check_header(chat.tabs, chat.minimize)
                assert chat.tabs.currentIndex() == 1 and not chat.unread and chat.tabs.tabText(1) == '聊天室'
                assert not console.checked_rooms() and not console.saved_texts.isVisible()
                chat.bubbles.clear()
                assert draft.text() == '平台草稿'
                edit = chat.composer.edit
                edit.setText('我把刚才的片段发给你')
                QTest.keyClick(edit, Qt.Key_Return)
                await wait(lambda: chat.messages.count() == 2 and any(e['type'] == 'chat' for e in peer_events))
                assert not edit.text() and not public and chat.messages.item(1).text() == '我把刚才的片段发给你'
                assert not chat.bubbles.isVisible()
                edit.setText('房间草稿')
                console.rooms.item(1).setCheckState(Qt.Checked)
                assert not chat.selected() and console.checked_rooms() == ['11']
                assert console.active_editor().text() == '平台草稿' and not edit.isVisible()
                def click_tab(index):
                    QTest.mouseClick(chat.tabs, Qt.LeftButton, pos=chat.tabs.tabRect(index).center())
                    QTest.qWait(35)
                    assert chat.tabs.currentIndex() == index and chat.tabs.isVisible()
                click_tab(1)
                click_tab(0)
                assert viewer.panel.isVisible() and not chat.selected()
                click_tab(1)
                assert chat.selected() and edit.text() == '房间草稿' and not console.checked_rooms()
                widths = viewer.picture_split.sizes()
                viewer.picture_split.setSizes([viewer.width() - 260, 260])
                for mode, index in (('light', 1), ('dark', 0)):
                    module.theme.apply(mode)
                    viewer.refresh_appearance()
                    tabs = console.console_tabs
                    QTest.mouseClick(tabs, Qt.LeftButton, pos=tabs.tabRect(index).center())
                    QTest.qWait(60)
                    assert tabs.currentIndex() == index and chat.tabs.currentIndex() == 1
                    check_header(chat.tabs, chat.minimize)
                    check_header(tabs, console.minimize)
                    if output:
                        viewer.chat_pane.grab().save(str(output / f'tabs-{mode}.png'))
                viewer.picture_split.setSizes(widths)
                console.sync_rooms()
                assert chat.selected() and console.rooms.item(0) is chat.card
                viewer.open_match_settings()
                viewer.match_settings.watch_chat_layout.setCurrentIndex(1)
                assert viewer.context.setting('watch_chat_split') is True
                viewer.match_settings.hide()
                QTest.qWait(60)
                assert viewer.panel.isVisible() and chat.room.isVisible() and chat.orientation() == Qt.Vertical
                assert not chat.tabs.isVisible()
                assert not chat.messages.viewport().autoFillBackground()
                assert all(h > 70 for h in chat.sizes()), chat.sizes()
                assert abs(chat.sizes()[0] - chat.sizes()[1]) < 8, chat.sizes()
                viewer.minimize_chat.click()
                assert not chat.isVisible()
                viewer.restore_chat.click()
                assert chat.room.isVisible() and viewer.panel.isVisible()
                # Exercise the same offset conversion with a known lock epoch, no fake live media.
                link.locked = True
                viewer.alignment.reference = '11'
                chat.moments.lock(True)
                assert not hasattr(viewer.replay, 'highlights')
                chat.composer.share.click()
                assert '10 秒' in viewer.notice.text()
                chat.moments.since -= 20
                labels = []
                def choose():
                    menu = QApplication.activePopupWidget()
                    if isinstance(menu, QMenu):
                        labels.extend(action.text() for action in menu.actions())
                        action = menu.actions()[0]
                        menu.setActiveAction(action)
                        QTest.keyClick(menu, Qt.Key_Return)
                QTimer.singleShot(50, choose)
                earliest = time.monotonic() - 5
                chat.composer.share.click()
                latest = time.monotonic() - 5
                assert labels == ['分享刚才 10 秒']
                await wait(lambda: any(e.get('moment') for e in peer_events))
                await wait(lambda: chat.messages.count() == 3)
                event = next(e for e in peer_events if e.get('moment'))
                assert event['moment']['kind'] == 'clip'
                stamp = (event['moment']['at_ms'] - link.offset) / 1000
                assert earliest - .01 <= stamp <= latest + .01
                assert not public and edit.text() == '房间草稿'
                clip = chat.messages.item(2)
                assert abs(clip.data(Qt.UserRole)[-1] - stamp) < .01
                with patch('plugins.match_sync.watch_clip.WatchClip') as player:
                    QTest.mouseClick(chat.messages.viewport(), Qt.LeftButton,
                                     pos=chat.messages.visualItemRect(clip).center())
                    player.return_value.play.assert_called_once()
                    viewer.alignment.reference = '22'
                    chat.messages.itemClicked.emit(clip)
                    player.return_value.play.assert_called_once()
                    viewer.alignment.reference = '11'
                    assert not viewer.replay.active
                window.skin_controller = SimpleNamespace(layer=SimpleNamespace(path='fixture', error=None, mask=0))
                viewer.refresh_appearance()
                assert 'rgba(' in chat.room.styleSheet()
                assert 'transparent' in chat.messages.styleSheet()
                assert not chat.messages.viewport().autoFillBackground()
                viewer.chat_pane.setObjectName('TestSkin')
                viewer.chat_pane.setAttribute(Qt.WA_StyledBackground)
                def sample_skin(color):
                    viewer.chat_pane.setStyleSheet(f'#TestSkin {{background: {color};}}')
                    QTest.qWait(50)
                    point = chat.messages.mapTo(viewer.chat_pane, chat.messages.rect().bottomRight())
                    image = viewer.chat_pane.grab().toImage()
                    scale = image.devicePixelRatio()
                    return image.pixelColor(int((point.x()-25)*scale), int((point.y()-12)*scale))
                dark, blue = sample_skin('#101010'), sample_skin('#467ea8')
                assert blue.blue() - dark.blue() > 25, (blue.name(), dark.name())
                if output:
                    viewer.chat_pane.grab().save(str(output / 'split.png'))
                    chat.set_split(False)
                    QTest.qWait(60)
                    viewer.chat_pane.grab().save(str(output / 'chat.png'))
                chat.set_split(True)
                assert peer.send_chat('分栏消息')
                await wait(lambda: chat.messages.count() == 4)
                assert not chat.unread and chat.bubbles.isVisible() and chat.bubbles.parent() is viewer.panel
                assert peer.send_chat('再来一条')
                await wait(lambda: chat.messages.count() == 5)
                assert len(chat.bubbles.pending) == 2
                QTest.qWait(300)
                if output:
                    viewer.chat_pane.grab().save(str(output / 'stack.png'))
                await wait(lambda: not chat.bubbles.isVisible())
                assert not chat.bubbles.timer.isActive()
                for i in range(30):
                    chat.messages.append_message(None, 1, str(i), 12345)
                QTest.qWait(40)
                bar = chat.messages.verticalScrollBar()
                assert bar.maximum() > 0
                bar.setValue(0)
                assert peer.send_chat('翻历史时不要强制跳到底部')
                await wait(lambda: chat.messages.count() == 36)
                assert chat.unread == 1 and bar.value() == 0
                chat.refresh()
                assert chat.unread == 1
                # When the viewport grows, the last row can become visible without
                # a valueChanged signal (the scrollbar stays at zero).
                bar.setRange(0, 0)
                assert not chat.unread
                chat.messages.doItemsLayout()
                assert bar.maximum() > 0
                assert peer.send_chat('滚动到底清零')
                await wait(lambda: chat.messages.count() == 37)
                assert chat.unread == 1
                chat.messages.scrollToBottom()
                assert not chat.unread
                assert not public
                room.leave()
                assert chat.bubbles.isHidden() and chat.tabs.isHidden()
                assert chat.card is None and not edit.text() and chat.messages.count() == 0
                assert viewer.panel.isVisible() and not chat.room.isVisible()
                room.handle(link, event)
                assert chat.messages.count() == 0
            finally:
                room.leave()
                link.stopped.set()
                if peer:
                    peer.stopped.set()
                await wait(lambda: not link.worker.is_alive() and (not peer or not peer.worker.is_alive()))
                viewer.close()
                viewer.deleteLater()
                app.processEvents()
    return dict(passed=True, loopback_users=2, card_exclusive=True, drafts_separate=True,
                split=True, moment=True, live_platform_sends=len(public))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', required=True, type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    sys.path[:0] = [str(args.host.resolve()), str(Path(__file__).resolve().parents[1])]
    os.environ['DDM_NO_SAVE'] = '1'
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtWidgets import QApplication, QWidget
    from plugins.match_sync import viewer as module
    app = QApplication([])
    module.theme.apply('dark')
    print(asyncio.run(check(app, QWidget(), module, args.output)))
