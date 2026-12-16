"""Check position against an actual Qt video surface and movable control bar."""
from types import SimpleNamespace
from unittest.mock import Mock
import unittest

from check_bili_watchlater import APP, plugin_module
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QWidget


class SubtitleTests(unittest.TestCase):
    def setUp(self):
        self.plugin = plugin_module.BiliWatchLaterPlugin()
        tile = self.tile = QWidget()
        tile.resize(800, 500)
        tile.video = QWidget(tile)
        tile.video.setGeometry(0, 20, 800, 400)
        tile.bottom = QWidget(tile)
        tile.bottom.setGeometry(0, 380, 800, 40)
        tile.show()
        APP.processEvents()
        self.binding = plugin_module._VodBinding(SimpleNamespace(bvid='sample'), None, tile)
        tile.room = {'watchlater_bvid': self.binding.bvid}
        self.binding.subtitle_on = True
        self.binding.subtitles = [('中文', 'caption.srt')]
        self.binding.state = 'playing'
        self.player = Mock(play_session='one')
        self.plugin._bindings[self.binding.bvid] = self.binding
        self.plugin._host_player = lambda _: self.player
        self.plugin.playback.mpv_command = Mock(return_value=True)

    def tearDown(self):
        self.plugin._bindings.clear()
        self.tile.close()
        self.tile.deleteLater()
        APP.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_subtitle_backdrop_is_file_local_and_applied_once_per_track(self):
        self.plugin.playback.apply_subtitle(self.binding, self.player)
        for key, value in (('sub-border-style', 'opaque-box'), ('sub-outline-color', '#A6000000'),
                           ('sub-outline-size', 4), ('sub-line-spacing', 12)):
            self.player._set.assert_any_call('file-local-options/' + key, value)
        self.player._set.reset_mock()
        self.plugin.playback.apply_subtitle(self.binding, self.player)
        self.player._set.assert_not_called()

    def test_unsupported_subtitle_style_keeps_caption_and_position(self):
        def set_option(key, value):
            if key == 'file-local-options/sub-border-style':
                raise ValueError('unsupported style')
        self.player._set.side_effect = set_option
        self.plugin.playback.apply_subtitle(self.binding, self.player)
        self.assertTrue(self.binding.subtitle_loaded)
        self.player._set.assert_called_with('file-local-options/sub-pos', 90)

    def test_caption_moves_immediately_on_show_hide_resize_and_only_for_overlap(self):
        self.plugin.playback.apply_subtitle(self.binding, self.player)
        key = 'file-local-options/sub-pos'
        self.player._set.assert_called_with(key, 90)
        self.tile.bottom.hide()
        self.player._set.assert_called_with(key, 100)
        self.tile.bottom.show()
        self.player._set.assert_called_with(key, 90)
        self.tile.bottom.move(0, 400)
        self.player._set.assert_called_with(key, 95)
        self.tile.video.resize(800, 380)
        self.player._set.assert_called_with(key, 100)
        self.player._set.reset_mock()
        self.plugin.playback.apply_subtitle(self.binding, self.player)
        self.tile.bottom.move(0, 440)
        self.player._set.assert_not_called()
        self.plugin.playback.mpv_command.assert_called_once()

    def test_bar_cannot_change_next_file_or_another_room(self):
        self.plugin.playback.apply_subtitle(self.binding, self.player)
        self.player._set.reset_mock()
        self.player.play_session = 'two'
        self.tile.bottom.hide()
        self.player.play_session = 'one'
        self.tile.room = {'room_id':'1001'}
        self.tile.bottom.show()
        self.player._set.assert_not_called()

    def test_toggle_off_does_not_follow_hidden_controls_and_reenable_resyncs(self):
        self.plugin.playback.apply_subtitle(self.binding, self.player)
        self.plugin.playback.toggle_subtitle(self.tile)
        self.player._set.reset_mock()
        self.tile.bottom.hide()
        self.player._set.assert_not_called()
        self.plugin.playback.toggle_subtitle(self.tile)
        self.player._set.assert_called_with('file-local-options/sub-pos', 100)


if __name__ == '__main__':
    unittest.main()
