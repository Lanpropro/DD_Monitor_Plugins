"""Playback lease for CE 1.1.1 hosts without begin_live_replay()."""
from contextlib import ExitStack
from urllib.parse import urlsplit

from PySide6.QtCore import QObject, QTimer, Qt
from shiboken6 import isValid

from ddm.video_surface import VideoSurface
from ddm.widget_support import TILE_BAR_HEIGHT


def replace_instance(stack, owner, name, replacement):
    """Restore the previous instance definition when this owner releases the hook."""
    original = owner.__dict__.get(name)
    present = name in owner.__dict__
    setattr(owner, name, replacement)

    def restore():
        if owner.__dict__.get(name) is replacement:
            if present:
                setattr(owner, name, original)
            else:
                delattr(owner, name)

    stack.callback(restore)


class PortablePlayback:
    def __init__(self, bridge, tile, player, detached):
        self.bridge, self.tile, self.player = bridge, tile, player
        self.request = player._play_request
        self.room = str(tile.room['room_id'])
        self.detached = detached
        self.history = self.surface = self.controls = None
        self.recording = self.showing = self.positioned = False
        self.seek_future = self.seek_target = None
        self.hooks = ExitStack()
        self.bar_hooks = ExitStack()
        connection = tile.muteToggled.connect(self._sync_history_mute)
        self.hooks.callback(QObject.disconnect, connection)
        original_stop = player._stop_media

        def stop_media(*args, **kwargs):
            self.close()
            return original_stop(*args, **kwargs)

        replace_instance(self.hooks, player, '_stop_media', stop_media)
        presentation = tile.presentation_control
        raise_overlays = presentation.raise_overlays

        def raise_with_history(*args, **kwargs):
            if self.showing:
                self.surface.setGeometry(tile.video.geometry())
                self.surface.setMask(tile.video.mask())
                self.surface.raise_()
            return raise_overlays(*args, **kwargs)

        replace_instance(self.hooks, presentation, 'raise_overlays', raise_with_history)

    @property
    def active(self):
        player, tile = self.player, self.tile
        return (self.detached is not None and not player._released and player._play_request is self.request
                and self.bridge.window.players.get(tile) is player and isValid(tile)
                and str(tile.room.get('room_id') or '') == self.room)

    def record(self, url):
        if not self.active or self.player.player is None:
            raise RuntimeError('直播源已变化')
        self.player.player.command_async('set', 'stream-record', url)
        self.recording = True
        self.bridge.sync_buttons()

    def play(self, url):
        target = urlsplit(url)
        if not self.active or target.scheme != 'http' or target.hostname != '127.0.0.1':
            raise RuntimeError('直播源已变化或回放地址不可用')
        if self.history is None:
            self.surface = VideoSurface(self.tile)
            self.surface.setAttribute(Qt.WA_TransparentForMouseEvents)
            self.surface.setGeometry(self.tile.video.geometry())
            self.history = self.bridge.context.create_workspace_player(self.surface)
            self.history.freeze_watch = False
            # The live decoder keeps its normal recovery logic. Local HLS seeks
            # can temporarily stop progress, which is expected for history.
            self.history._recover_decoder = lambda **_kwargs: False
        self._hide_history()
        self.seek_future = self.seek_target = None
        self.positioned = False
        self.history.play(url, 'replay-history', options=self.request[3])

    def _ready(self):
        return (self.active and self.history is not None and self.history._media is not None
                and self.history._prop('path') == self.history._media)

    def position(self):
        if not self._ready():
            return None
        timing = self.history.playback_timing()
        if (not self.showing and self.positioned and timing[0] is not None
                and not self.history._prop('seeking', False)
                and self.history._prop('vo-configured', False)):
            self.showing = True
            self.surface.show()
            self.tile.raise_overlays()
            self._mute_live(True)
            self.tile.pause_button.set_paused(self.history.paused)
        if self.showing:
            self.history.sync_audio(int(self.tile.volume), self.tile.muted, int(self.tile.audio_channel))
        return timing

    def seek(self, seconds, *, exact):
        if (not self._ready() or self.history._prop('time-pos') is None
                or not self.history._prop('seekable', False)):
            return False
        target = seconds, exact
        if self.seek_future is not None:
            if not self.seek_future.done():
                return False
            finished, self.seek_future = self.seek_future, None
            try:
                finished.result()
            except (OSError, RuntimeError, SystemError, ValueError):
                return False
            if target == self.seek_target:
                self.positioned = True
                return True
        mode = 'absolute+exact' if exact else 'absolute+keyframes'
        self.seek_future = self.history.player.command_async('seek', seconds, mode)
        self.seek_target = target
        return False

    def pause(self, paused):
        if self.history is not None and self.active:
            self.history.set_paused(paused)
            if self.showing:
                self.tile.pause_button.set_paused(paused)

    @property
    def paused(self):
        return self.history is not None and self.history.paused

    def toggle_pause(self):
        if self.showing:
            self.pause(not self.history.paused)
        return self.showing

    def _mute_live(self, muted):
        player = self.player
        player._replay_muted = muted
        if player.player is not None and not player._released:
            player.player.command_async('set', 'mute', 'yes' if player.muted or muted else 'no')

    def _sync_history_mute(self, _room, muted):
        if self.showing:
            self.history.set_muted(muted)

    def _hide_history(self):
        if self.history is not None:
            self.history.set_muted(True)
            self.surface.hide()
        if self.showing:
            self.showing = False
            self._mute_live(False)
            if isValid(self.tile):
                self.tile.pause_button.set_paused(self.tile.paused)

    def return_live(self):
        self._hide_history()
        if self.history is not None:
            self.history.stop(keep_core=True)
            self.seek_future = self.seek_target = None
            self.positioned = False

    def attach_controls(self, widget):
        self.controls = widget
        tile = self.tile
        bar, presentation = tile.bottom, tile.presentation_control
        widget.setParent(bar)
        bar.contrast_groups += ((widget,),)
        original_buttons = presentation.layout_bottom_controls
        original_geometry = bar.set_tile_geometry

        def layout_video():
            fullscreen = bool(tile.property('fullscreen'))
            inset = 0 if fullscreen or (tile.wall_seamless and not tile.property('dropActive')) else 1
            overlay = fullscreen or presentation.windowed_bar_over_video()
            height = max(1, tile.height() - (inset if overlay else 2 * TILE_BAR_HEIGHT))
            tile.video.setGeometry(inset, inset, max(1, tile.width() - 2 * inset), max(1, height - inset))
            return inset, height

        def layout_buttons():
            original_buttons()
            layout = bar.layout()
            margin = layout.contentsMargins()
            if margin.top() == 4:
                layout.setContentsMargins(margin.left(), 4 + TILE_BAR_HEIGHT, margin.right(), margin.bottom())

        def set_geometry(x, y, width, height):
            if bar.property('overVideo') and not tile._presentation_changing:
                slide = round(TILE_BAR_HEIGHT * tile._bar_progress)
                y -= TILE_BAR_HEIGHT - slide
                height = 2 * TILE_BAR_HEIGHT
            original_geometry(x, y, width, height)
            widget.setGeometry(0, 0, width, TILE_BAR_HEIGHT)

        replace_instance(self.bar_hooks, presentation, 'layout_video_area', layout_video)
        replace_instance(self.bar_hooks, presentation, 'layout_bottom_controls', layout_buttons)
        replace_instance(self.bar_hooks, bar, 'set_tile_geometry', set_geometry)
        widget.show()
        if tile.property('fullscreen'):
            tile.set_fullscreen_controls_hidden(False)
        tile._layout_areas()
        self.bridge.sync_buttons()

    def detach_controls(self):
        widget, self.controls = self.controls, None
        self.bar_hooks.close()
        if widget is None:
            return
        if isValid(widget):
            widget.hide()
            widget.deleteLater()
        if isValid(self.tile):
            bar = self.tile.bottom
            bar.contrast_groups = tuple(group for group in bar.contrast_groups if group != (widget,))
            self.tile._bottom_layout_signature_value = None
            self.tile._layout_areas()
        self.bridge.sync_buttons()

    def notice(self, message):
        if self.active:
            self.bridge.context.notify(message, rooms=(self.tile.room,), kind='info')

    def close(self):
        detached, self.detached = self.detached, None
        if detached is None:
            return
        self.hooks.close()
        if self.recording and self.player.player is not None:
            self.player.player.command_async('set', 'stream-record', '')
        self.recording = False
        self._hide_history()
        history, surface = self.history, self.surface
        self.history = self.surface = self.seek_future = None
        if history is not None:
            history.request_stop()

            def dispose():
                history.release()
                surface.deleteLater()

            if self.bridge.window._closing:
                dispose()
            else:
                QTimer.singleShot(120, self.bridge.window, dispose)
        self.detach_controls()
        detached()
        self.bridge.sync_buttons()
