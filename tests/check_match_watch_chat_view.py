"""Offscreen room history, sharing card and scroll checks without network access."""
import argparse
import os
from pathlib import Path
import sys


def check(app, output):
    from PySide6.QtCore import QDateTime, Qt
    from PySide6.QtGui import QPixmap
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QLabel
    from ddm import theme
    from types import SimpleNamespace
    from plugins.match_sync.watch_chat_view import WatchChatView
    from plugins.match_sync.watch_profile import sidebar_profile

    view = WatchChatView()
    view.setAttribute(Qt.WA_DontShowOnScreen)
    view.resize(320, 455)
    view.show()
    app.processEvents()
    portrait = QPixmap(str(Path(__file__).resolve().parents[1] / 'plugins/match_sync/icon.png'))
    avatar = QLabel()
    avatar.setPixmap(portrait)
    row = SimpleNamespace(platform='bilibili', uid='3315826', uname='岛屿电台', avatar=avatar)
    profile = sidebar_profile(SimpleNamespace(context=SimpleNamespace(window=SimpleNamespace(
        sidebar=SimpleNamespace(account_row=row)))))
    other = dict(platform='huya', nickname='小熊软糖', id='12784009')
    when = QDateTime.fromString('2026-12-12 20:32:08', 'yyyy-MM-dd HH:mm:ss').toMSecsSinceEpoch()
    calls = []
    view.play_requested.connect(lambda stamp, text: calls.append((stamp, text)))
    view.append_message(other, 0, '刚才那波看到了吗？', when)
    view.append_message(profile, 1, '看到了！最后几秒太精彩了', when + 8000, own=True)
    view.append_message(None, 2, '我刚好错过了，能分享一下吗？', when + 20000)
    view.append_message(other, 0, '比赛高光 · 关键回合', when + 25000, 432.1)
    view.append_message(None, 2, '画中画看到了，谢谢！', when + 41000)
    app.processEvents()
    assert view.count() == 5
    assert view.item(1).data(Qt.DecorationRole).width() == 26
    assert 'ID 3315826 20:32:16' in view.item(1).data(Qt.AccessibleTextRole)
    assert '访客 3' in view.item(2).data(Qt.AccessibleTextRole)
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        assert view.grab().save(str(output))
    for width, mode in ((280, 'light'), (400, 'dark')):
        theme.apply(mode)
        view.resize(width, 455)
        view.refresh_design()
        app.processEvents()
        assert not view.horizontalScrollBar().isVisible()
        QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=view.visualItemRect(view.item(0)).center())
        assert not calls
        QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=view.visualItemRect(view.item(3)).center())
        assert calls == [(432.1, '比赛高光 · 关键回合')]
        QTest.keyClick(view, Qt.Key_Return)
        assert calls == [(432.1, '比赛高光 · 关键回合')] * 2
        calls.clear()
        if output:
            assert view.grab().save(str(output.with_name(f'{mode}-{width}.png')))

    view.clear()
    text = '<img src="file:///bad">' + 'M' * 170
    view.append_message(other, 0, text, when)
    view.append_message(None, 2, 'ok', when)
    app.processEvents()
    assert view.item(0).text() == text
    wide = view.sizeHintForRow(0)
    assert wide > view.sizeHintForRow(1)
    view.resize(280, 250)
    app.processEvents()
    assert view.sizeHintForRow(0) > wide
    assert view.visualItemRect(view.item(0)).height() == view.sizeHintForRow(0)

    view.clear()
    for i in range(200):
        view.append_message(None, 0, str(i), when)
    app.processEvents()
    bar = view.verticalScrollBar()
    assert bar.maximum() == bar.value() > 0, (bar.maximum(), bar.value())
    bar.setValue(bar.maximum() // 2)
    before = view.itemAt(1, 1)
    top = view.visualItemRect(before).top()
    view.append_message(None, 1, '200', when)
    app.processEvents()
    assert view.count() == 200 and view.item(0).text() == '1'
    assert view.itemAt(1, 1) is before and view.visualItemRect(before).top() == top
    view.clear()
    assert view.count() == 0
    view.close()
    print('PASS: avatars, IDs, guest, timestamp, playback action, plain text, themes and bounded history')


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
    check(app, args.output)
    app.shutdown()
