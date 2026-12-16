"""Independent Tencent Video platform entry."""
from pathlib import Path

from ddm import plugins as api


# The host loads the entry file as a standalone module.
__path__ = [str(Path(__file__).parent)]
__package__ = __name__
if __spec__ is not None:
    __spec__.submodule_search_locations = __path__

from .platform import TencentVideoPlatform
from .playback_account import TencentPlaybackAccount


class TencentVideoPlugin(api.Plugin):
    def on_load(self, context):
        directory = getattr(context, 'account_browser_directory', None)
        self.account = (TencentPlaybackAccount(directory(), lambda: self.platform.close_playback_sessions())
                        if callable(directory) else None)
        self.platform = TencentVideoPlatform(self.account)
        context.register_platform(self.platform)

    def on_unload(self):
        if self.account is not None:
            self.account.close()
        else:
            self.platform.close_playback_sessions()


plugin = TencentVideoPlugin()
