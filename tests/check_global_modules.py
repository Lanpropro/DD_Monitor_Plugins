"""Overseas module ownership and isolated protocol imports; no accounts/network."""
import argparse
import ast
import importlib
import os
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch

parser = argparse.ArgumentParser()
parser.add_argument('--host', type=Path, required=True)
args, remaining = parser.parse_known_args()
sys.path.insert(0, str(args.host.resolve()))
os.environ['DDM_NO_SAVE'] = '1'
ROOT = Path(__file__).resolve().parents[1]
package = types.ModuleType('isolated_global')
package.__path__ = [str(ROOT / 'plugins/global_live')]
sys.modules[package.__name__] = package


class ModuleTests(unittest.TestCase):
    def test_platforms_have_separate_modules_without_running_entry(self):
        for module, name, kind in [('twitch_platform', 'TwitchPlatform', 'twitch'),
                ('youtube_platform', 'YouTubePlatform', 'youtube'), ('chzzk', 'ChzzkPlatform', 'chzzk')]:
            implementation = importlib.import_module('isolated_global.' + module)
            platform = getattr(implementation, name)()
            self.assertEqual(platform.kind, kind)
            self.assertEqual(type(platform).__module__, 'isolated_global.' + module)
        self.assertFalse(hasattr(package, 'plugin'))

    def test_quality_state_belongs_to_each_instance(self):
        public = importlib.import_module('isolated_global.public_live')
        first, second = public.PublicLivePlatform(), public.PublicLivePlatform()
        first._qualities['fixture'] = []
        self.assertNotIn('fixture', second._qualities)

    def test_shared_http_exports_and_retry_ownership(self):
        http = importlib.import_module('isolated_global.public_http')
        public = importlib.import_module('isolated_global.public_live')
        for name in ('public_request', 'official_url', 'image_url', 'thumbnail'):
            self.assertIs(getattr(public, name), getattr(http, name))
        first, second = Mock(), Mock()
        first.raise_for_status.side_effect = http.requests.HTTPError()
        with patch.object(http.requests, 'get', side_effect=[first, second]) as request:
            self.assertIs(http.public_request('get', 'https://fixture.test', timeout=(4, 8)), second)
        first.close.assert_called_once_with()
        second.close.assert_not_called()
        self.assertEqual(request.call_count, 2)
        self.assertEqual(request.call_args_list[0], request.call_args_list[1])

    def test_hls_selection_and_failed_request_cleanup(self):
        hls = importlib.import_module('isolated_global.public_hls')
        public = importlib.import_module('isolated_global.public_live')
        platform = importlib.import_module('isolated_global.twitch_platform').TwitchPlatform()
        self.assertIs(platform._quality_streams, hls.quality_streams)
        tiers = [{'qn': 10000}, {'qn': 5}, {'qn': 6}]
        for qn, preview, index in [(10000, True, 2), (public.AUTO_QUALITY, False, 2),
                                   (5, False, 1), (99, False, 0)]:
            self.assertIs(hls.select_quality(tiers, qn, preview), tiers[index])
        with patch.object(public, 'Streamlink') as factory, patch.object(platform, 'parser') as parser:
            parser.return_value.streams.return_value = {}
            with self.assertRaisesRegex(RuntimeError, '取流失败'):
                platform.play_url('twitch:fixture')
            factory.assert_called_once_with({'http-timeout': 8, 'webbrowser': False})
            self.assertEqual(factory.return_value.http.request.keywords, {'retries': 2})
            factory.return_value.http.close.assert_called_once_with()
            self.assertFalse(platform._qualities)

    def test_account_protocols_import_without_other_platform(self):
        for module in ('twitch_accounts', 'twitch_oauth', 'twitch_rooms',
                       'youtube_accounts', 'youtube_oauth', 'youtube_rooms'):
            tree = ast.parse((ROOT / 'plugins/global_live' / (module + '.py')).read_text(encoding='utf-8'))
            other = 'youtube' if module.startswith('twitch') else 'twitch'
            self.assertFalse(any(isinstance(node, ast.ImportFrom) and other in (node.module or '')
                                 for node in ast.walk(tree)))
            importlib.import_module('isolated_global.' + module)

    def test_entry_only_composes_and_keeps_legacy_exports(self):
        path = ROOT / 'plugins/global_live/plugin.py'
        tree = ast.parse(path.read_text(encoding='utf-8'))
        self.assertEqual([node.name for node in tree.body if isinstance(node, ast.ClassDef)], ['GlobalLivePlugin'])
        self.assertFalse(any(isinstance(node, ast.FunctionDef) for node in tree.body))
        from ddm.plugins import PluginManager
        manager = PluginManager(plugins_dir=str(ROOT / 'plugins'), enabled=['global_live'])
        try:
            manager.load()
            entry = sys.modules['ddm_plugin_global_live']
            for kind, name in [('twitch', 'TwitchPlatform'), ('youtube', 'YouTubePlatform')]:
                self.assertIsInstance(manager.platforms[kind], getattr(entry, name))
        finally:
            manager.unload()


if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0]] + remaining)
