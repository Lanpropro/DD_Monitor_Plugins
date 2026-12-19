"""Project material coverage and native interaction without playback or account data."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from check_ddcut_ranges_chat import app, args, remainder, ui
from PySide6.QtCore import QEvent, QMimeData, Qt
from PySide6.QtGui import QContextMenuEvent, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QVBoxLayout, QWidget
from ddcut_ranges_test.project import new_project, place_media
from ddcut_ranges_test.emoji_stickers import EMOJI, EMOJI_GROUPS, MOTIONS, sticker_pose
from ddcut_ranges_test.graphic_style import TEXT_PRESETS, validate_style
from ddcut_ranges_test.project_assets import (GraphicChoices, ProjectMaterialList, STICKER_MIME,
                                              dragged_sticker, material_usage, text_preset_values)
from ddcut_ranges_test.review_layout import inspector_page


class ProjectMaterialsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = new_project(free_tracks=True)
        self.paths = []
        for number in range(3):
            path = Path(folder.name) / f'{number}.mp4'
            path.touch()
            self.paths.append(str(path))
            self.data['media'][str(path)] = {
                'title': f'工程素材 {number}', 'type': 'video', 'duration': 1152,
                'room': {'uname': '主播名称'}, 'has_audio': True,
            }

    def test_coverage_deduplicates_overlapping_tracks_and_counts_repeats(self):
        path, other, _ = self.paths
        place_media(self.data, path, 0, source_in=14, length=5, speed=2)
        place_media(self.data, path, 3, track=2, source_in=57, length=5)
        place_media(self.data, path, 15, source_in=14, length=5)
        place_media(self.data, other, 13, length=1)
        self.data['layers'][-1]['duration'] = 2
        self.assertEqual(material_usage(self.data), {path: 13, other: 2})

    def test_emoji_groups_keep_dynamic_choice_and_support_drop(self):
        self.assertGreater(len(EMOJI), 150)
        self.assertEqual(set(MOTIONS), set(EMOJI))
        editor = Mock()
        panel = GraphicChoices(editor, stickers=True)
        self.addCleanup(panel.close)
        panel.mode.setCurrentIndex(1)
        mime = QMimeData()
        self.assertEqual(panel.group.currentText(), '全部')
        self.assertEqual([button.emoji for button in panel.buttons], EMOJI)
        for index, group in enumerate(EMOJI_GROUPS.values(), start=1):
            panel.group.setCurrentIndex(index)
            self.assertEqual([button.emoji for button in panel.buttons], group)
            button = panel.buttons[-1]
            button.click()
            editor.add_emoji.assert_called_with(button.emoji, dynamic=True)
            for emoji in group:
                mime.setData(STICKER_MIME, f'1:{emoji}'.encode())
                self.assertEqual(dragged_sticker(mime), (emoji, True))
                self.assertNotEqual(sticker_pose(MOTIONS[emoji], .38), (0, 1, 0))
        panel.mode.setCurrentIndex(0)
        panel.buttons[-1].click()
        editor.add_emoji.assert_called_with(button.emoji, dynamic=False)

    def test_text_presets_and_emoji_grid_fit_sidebar(self):
        editor = Mock()
        self.assertGreaterEqual(len(TEXT_PRESETS), 15)
        for name, preset in TEXT_PRESETS:
            with self.subTest(name=name):
                validate_style(text_preset_values(preset)['text_style'])
        for stickers in (False, True):
            choices = GraphicChoices(editor, stickers=stickers)
            if stickers:
                self.assertEqual(choices.group.currentIndex(), 0)
            else:
                choices.buttons[-1].click()
                editor.add_styled_text.assert_called_once_with(TEXT_PRESETS[-1][1])
            host = QWidget()
            host.setAttribute(Qt.WA_DontShowOnScreen)
            self.addCleanup(host.close)
            container = QWidget(host, objectName='replayWorkspace')
            scroll = inspector_page(choices)
            QVBoxLayout(host).addWidget(container)
            QVBoxLayout(container).addWidget(scroll)
            host.show()
            for mode, width in (('light', 420), ('dark', 270)):
                ui.theme.apply(mode)
                host.setStyleSheet(ui.theme.qss())
                ui.Workspace.apply_workspace_stylesheet(container)
                host.resize(width, 490)
                app.processEvents()
                self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
                for button in choices.buttons:
                    self.assertTrue(choices.rect().contains(button.geometry()))
                    self.assertGreaterEqual(button.width(), button.iconSize().width())
                if args.screenshots:
                    name = 'emoji' if stickers else 'text'
                    host.grab().save(str(args.screenshots / f'project-{name}-{mode}-{width}.png'))

    def test_source_length_usage_hover_append_and_missing_media(self):
        path, second, missing = self.paths
        place_media(self.data, path, 0, source_in=48, length=122.2)
        Path(missing).unlink()
        listing = ProjectMaterialList()
        listing.setAttribute(Qt.WA_DontShowOnScreen)
        self.addCleanup(listing.close)
        listing.setSpacing(3)
        listing.resize(352, 370)
        listing.show()
        listing.set_project(self.data)
        app.processEvents()
        first = listing.itemWidget(listing.item(0))
        self.assertEqual(first.thumbnail.duration, '00:19:12')
        self.assertEqual(first.author_name.text(), '主播名称')
        self.assertEqual(first.recorded_at.text(), '已用 02:02.200')
        self.assertIn('未使用', listing.item(1).data(Qt.AccessibleTextRole))
        self.assertIn('缺失', listing.item(2).data(Qt.AccessibleTextRole))
        self.assertTrue(listing.viewport().rect().contains(first.recorded_at.mapTo(
            listing.viewport(), first.recorded_at.rect().bottomRight())))
        chosen = []
        listing.appendRequested.connect(lambda: chosen.append(listing.currentItem().data(Qt.UserRole)))
        listing.setCurrentRow(0)
        middle = listing.visualItemRect(listing.item(1)).center()
        def hover(point):
            app.sendEvent(listing.viewport(), QMouseEvent(QEvent.MouseMove, point, listing.viewport().mapToGlobal(point),
                                                        Qt.NoButton, Qt.NoButton, Qt.NoModifier))
        hover(middle)
        self.assertTrue(listing.quick_add.isVisible())
        self.assertEqual(listing.currentRow(), 0)
        QTest.mouseClick(listing.quick_add, Qt.LeftButton)
        self.assertEqual(chosen, [second])
        QTest.mouseClick(listing.viewport(), Qt.LeftButton, pos=middle)
        QTest.mouseDClick(listing.viewport(), Qt.LeftButton, pos=middle)
        QTest.mouseRelease(listing.viewport(), Qt.LeftButton, pos=middle)
        self.assertEqual(chosen, [second, second])
        last = listing.visualItemRect(listing.item(2)).center()
        hover(last)
        self.assertTrue(listing.quick_add.isHidden())
        with patch.object(listing.actions_menu, 'popup') as popup:
            event = QContextMenuEvent(QContextMenuEvent.Mouse, last, listing.viewport().mapToGlobal(last))
            app.sendEvent(listing.viewport(), event)
            popup.assert_called_once()
            self.assertEqual(listing.currentRow(), 2)
        listing.set_project(self.data)
        self.assertEqual(listing.currentRow(), 2)
        self.assertTrue(listing.quick_add.isHidden())

    def test_long_titles_in_native_theme_at_smallest_sidebar(self):
        first = self.paths[0]
        self.data['media'][first]['title'] = '超长标题' * 20
        self.data['media'][first]['room']['uname'] = '很长的主播名' * 8
        place_media(self.data, first, 0, length=122.2)
        host = QWidget()
        host.setAttribute(Qt.WA_DontShowOnScreen)
        self.addCleanup(host.close)
        container = QWidget(host, objectName='replayWorkspace')
        listing = ProjectMaterialList()
        listing.setSpacing(3)
        listing.setObjectName('replayMaterialList')
        QVBoxLayout(host).addWidget(container)
        QVBoxLayout(container).addWidget(listing)
        host.show()
        for mode in ('dark', 'light'):
            ui.theme.apply(mode)
            host.setStyleSheet(ui.theme.qss())
            ui.Workspace.apply_workspace_stylesheet(container)
            for width in (270, 420):
                host.resize(width, 310)
                listing.set_project(self.data)
                app.processEvents()
                item = listing.item(0)
                card = listing.itemWidget(item)
                self.assertGreaterEqual(listing.visualItemRect(item).height(), card.sizeHint().height())
                self.assertEqual(card.geometry(), listing.visualItemRect(item))
                self.assertLessEqual(card.height(), card.thumbnail.height() + 18)
                self.assertEqual(card.recorded_at.text(), '已用 02:02' if width == 270 else '已用 02:02.200')
                self.assertIn('已用 02:02.200', item.toolTip())
                for left, right in ((card.title, card.kind), (card.author_name, card.recorded_at)):
                    left_end = left.mapTo(card, left.rect().bottomRight())
                    right_start = right.mapTo(card, right.rect().topLeft())
                    self.assertLess(left_end.x(), right_start.x())
                    self.assertGreaterEqual(left_end.y(), right_start.y())
                for label in (card.title, card.author_name, card.recorded_at, card.kind):
                    self.assertTrue(card.rect().contains(label.mapTo(card, label.rect().bottomRight())))
                if args.screenshots:
                    listing.grab().save(str(args.screenshots / f'project-materials-{mode}-{width}.png'))


if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0], *remainder])
