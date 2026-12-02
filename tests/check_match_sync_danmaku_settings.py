"""The chat panel follows host sizing and the overlay keeps its own settings."""
import argparse
from copy import deepcopy
from importlib import import_module
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import Mock, patch


def check_sidebar_font(viewer, host):
    from PySide6.QtTest import QTest

    panel = viewer.panel
    document = panel.body.document()
    assert document.defaultFont().pixelSize() == 13
    message = 'Existing chat message'
    panel.add_event({'uname': 'fixture', 'text': message})
    with patch.dict(host.settings), patch.object(panel, 'apply_style', wraps=panel.apply_style) as apply_style:
        host.settings['danmaku_font_size'] = 24
        QTest.qWait(1100)
        assert document.defaultFont().pixelSize() == 24, 'Visible chat must follow the host font size'
        assert document.find(message).charFormat().font().pixelSize() == 24
        apply_style.assert_called_once()

        viewer.set_chat_visible(False)
        host.settings['danmaku_font_size'] = 18
        QTest.qWait(600)
        assert document.defaultFont().pixelSize() == 24, 'Collapsed chat must not restyle in the background'
        viewer.set_chat_visible(True)
        assert document.defaultFont().pixelSize() == 18
        assert document.find(message).charFormat().font().pixelSize() == 18


def check(app, host, module, output=None):
    from ddm import plugins
    from ddm.widgets import Tile
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtWidgets import QCheckBox, QLabel
    own = import_module(module.__package__ + '.danmaku_settings')
    host.settings = dict(video_danmaku_color_mode='custom', video_danmaku_color='#ffffff',
        video_danmaku_area=25, video_danmaku_size=20, video_danmaku_speed=90,
        video_danmaku_opacity=60, video_danmaku_outline_width=1, video_danmaku_scale=True,
        video_danmaku_scale_curve=[[0, 0], [720, 1], [1440, 4]],
        super_chat_enabled=False)
    host.rooms = []
    original = deepcopy(host.settings)
    host.open_settings = Mock(side_effect=AssertionError('Must not open global settings'))
    with tempfile.TemporaryDirectory() as directory:
        context = plugins.PluginContext(plugins.PluginManager(window=host, plugins_dir=directory), 'own_danmaku')
        viewer = module.Viewer(context, {})
        normal = Tile({}, host)
        reopened = None
        try:
            viewer.setAttribute(Qt.WA_DontShowOnScreen)
            viewer.resize(1500, 900)
            viewer.show()
            check_sidebar_font(viewer, host)
            viewer.add_room('1', {'alias': 'Blue', 'color': '#38bdf8'})
            viewer.add_room('2', {'alias': 'Pink', 'color': '#fb7185'})
            menu = viewer.picture.danmaku_settings_menu
            overlay = viewer.video_danmaku
            assert isinstance(menu, own.MatchDanmakuSettings)
            assert viewer.picture.video_danmaku_overrides is not None
            assert overlay.settings['video_danmaku_color_mode'] == 'original'
            assert overlay.settings['video_danmaku_scale_curve'] is None
            assert overlay.settings['video_danmaku_size'] == 20
            assert overlay.settings['super_chat_enabled'] is False, 'Keep host super-chat settings'
            assert [item for item in menu.findChildren(QCheckBox) if item is not menu.super_chat] == [menu.scale]
            assert not any('缩放曲线' in label.text() for label in menu.findChildren(QLabel))
            assert not hasattr(menu, 'color_button') and not hasattr(menu, 'scale_curve')
            for row in viewer.rows.values():
                assert overlay._comment_color({'color': row.color}).name() == row.color
            normal.apply_video_danmaku_settings(host.settings)
            assert normal.video_danmaku._comment_color({'color': '#38bdf8'}).name() == '#ffffff'
            assert normal.video_danmaku_overrides is None
            assert hasattr(normal.danmaku_settings_menu, 'color_button'), 'Host menu remains intact'

            menu.controls['video_danmaku_size'].setValue(37)
            menu.controls['video_danmaku_outline_width'].setValue(0)
            menu.scale.setChecked(False)
            assert overlay.settings['video_danmaku_size'] == 37
            assert overlay.settings['video_danmaku_outline_width'] == 0
            assert menu.labels['video_danmaku_outline_width'].text() == '0 px'
            assert overlay.settings['video_danmaku_scale'] is False
            assert host.settings == original, 'Plugin sliders cannot write host settings'
            saved = context.setting('overlay_settings')
            assert saved['video_danmaku_size'] == 37 and saved['video_danmaku_color_mode'] == 'original'
            assert saved['video_danmaku_scale_curve'] is None

            # The public Tile API may reapply host settings; independent values still win.
            changed = dict(host.settings, video_danmaku_color='#00ff00', video_danmaku_size=55)
            viewer.picture.apply_video_danmaku_settings(changed)
            assert overlay.settings['video_danmaku_size'] == 37
            assert overlay._comment_color({'color': '#fb7185'}).name() == '#fb7185'
            viewer.select_main('2')
            assert viewer.picture.video_danmaku_overrides == saved
            assert overlay.settings['video_danmaku_color_mode'] == 'original'
            with patch.object(menu, 'open_at') as opened:
                viewer.picture.danmaku_settings_button.click()
                opened.assert_called_once()
                opened.reset_mock()
                viewer._open_danmaku_settings()
                opened.assert_called_once()
            host.open_settings.assert_not_called()
            menu.setAttribute(Qt.WA_DontShowOnScreen)
            menu.open_at(viewer.picture.danmaku_settings_button)
            app.processEvents()
            assert menu.width() > 300 and menu.height() < 600
            if own.PlaybackSettingsMenu is not None:
                from ddm.playback_material import refresh_plugin_popups
                from ddm.settings_backdrop import blur_available

                def panel_alpha():
                    point = menu.holder.mapTo(menu, QPoint(6, 6))
                    image = menu.grab().toImage()
                    return image.pixelColor(point * image.devicePixelRatio()).alpha()

                assert isinstance(menu, own.PlaybackSettingsMenu)
                assert panel_alpha() == 255
                hwnd = menu.winId()
                host.settings.update(settings_glass_enabled=True, settings_glass_opacity=30)
                refresh_plugin_popups(host)
                assert menu.isVisible() and menu.winId() == hwnd
                if blur_available():
                    assert menu.property('settings_glass_enabled')
                    assert abs(panel_alpha() - 77) <= 1, panel_alpha()
                    host.settings['settings_glass_opacity'] = 70
                    refresh_plugin_popups(host)
                    assert abs(panel_alpha() - 179) <= 1, panel_alpha()
                else:
                    assert not menu.property('settings_glass_enabled') and panel_alpha() == 255
                host.settings.clear()
                host.settings.update(original)
                refresh_plugin_popups(host)
                assert panel_alpha() == 255
            if output:
                menu.grab().save(str(output))
            menu.hide()
            reopened = module.Viewer(context, {})
            assert reopened.video_danmaku.settings['video_danmaku_size'] == 37
            assert reopened.video_danmaku.settings['video_danmaku_scale'] is False
            assert reopened.video_danmaku.settings['video_danmaku_color_mode'] == 'original'
            assert reopened.video_danmaku.settings['video_danmaku_scale_curve'] is None
        finally:
            if reopened is not None:
                reopened.close()
                reopened.deleteLater()
            normal.close()
            normal.deleteLater()
            viewer.close()
            viewer.deleteLater()
            app.processEvents()
    return dict(passed=True, sidebar_font_follows_host=True, room_colors_preserved=True, plugin_settings_persisted=True,
                host_settings_untouched=True, host_menu_preserved=True,
                no_curve_or_color_picker=True, local_button_entry=True,
                host_reapply_and_main_switch=True, real_messages=0, media_playback=False)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', type=Path, required=True)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    sys.path[:0] = [str(args.host), str(Path(__file__).resolve().parents[1])]
    os.environ['DDM_NO_SAVE'] = '1'
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtWidgets import QApplication, QWidget
    from plugins.match_sync import viewer as module
    app = QApplication([])
    module.theme.apply('dark')
    print(check(app, QWidget(), module, args.output))
