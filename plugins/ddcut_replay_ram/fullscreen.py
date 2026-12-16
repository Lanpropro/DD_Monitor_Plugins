"""Restore the room's windowed quality after the host's fullscreen upgrade."""
from contextlib import ExitStack

from ddm.auto_quality import AUTO_QUALITY
from ddm.streamer_defaults import source_quality_option
from PySide6.QtCore import QObject

from .portable_playback import replace_instance


class FullscreenQuality:
    def __init__(self, host):
        self.host = host
        self.saved = self.change = None
        self.hooks = ExitStack()
        control = host.fullscreen_control
        enter, leave = control.on_fullscreen, control.exit_fullscreen
        host_upgrades = callable(getattr(host, '_upgrade_fullscreen_quality', None))

        def enter_and_remember(tile):
            entering = host._fullscreen_tile is None
            previous = tile.quality
            enter(tile)
            if entering and host._fullscreen_tile is tile:
                if not host_upgrades:
                    self._upgrade(tile)
                if tile.quality != previous:
                    self.saved = (tile, str(tile.room.get('room_id') or ''), previous)
                    # A later explicit quality change takes precedence over the temporary upgrade.
                    self.change = tile.qualityChanged.connect(self._forget)

        def leave_and_restore():
            leave()
            if host._fullscreen_tile is None:
                self._restore()

        replace_instance(self.hooks, control, 'on_fullscreen', enter_and_remember)
        replace_instance(self.hooks, control, 'exit_fullscreen', leave_and_restore)

    def _upgrade(self, tile):
        # Hosts with the native replay interface may lack CE 1.1.1's upgrade method.
        if (tile.quality == AUTO_QUALITY or tile in self.host._capture_quality
                or tile.room.get('_streamer_playback') or getattr(tile, 'quality_locked', False)
                or source_quality_option(tile.quality_options) is not None):
            return
        highest = next((int(option['qn']) for option in tile.quality_options
                        if int(option['qn']) != AUTO_QUALITY), 10000)
        if highest != tile.quality:
            tile.set_quality(highest)

    def _forget(self, *_):
        self.saved = None
        if self.change is not None:
            QObject.disconnect(self.change)
            self.change = None

    def _restore(self):
        saved = self.saved
        self._forget()
        if saved is None:
            return
        tile, room, quality = saved
        if (tile in self.host.wall.tiles and str(tile.room.get('room_id') or '') == room
                and tile not in self.host._capture_quality and tile.quality != quality):
            tile.set_quality(quality)

    def close(self):
        self.hooks.close()
        self._restore()
