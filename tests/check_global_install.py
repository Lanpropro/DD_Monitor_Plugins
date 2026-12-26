"""Offline lifecycle checks for independently installed overseas ZIPs."""
from copy import deepcopy
from hashlib import sha256
from itertools import permutations
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from check_platform_packages import archive_for, remaining
from ddm import plugin_updates
from ddm.plugins import PluginManager
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QWidget

KINDS = ('twitch', 'youtube', 'chzzk')
SINGLES = tuple(kind + '_live' for kind in KINDS)


def snapshot(folder):
    return {path.relative_to(folder): sha256(path.read_bytes()).digest()
            for path in folder.rglob('*') if path.is_file() and '__pycache__' not in path.parts}


class GlobalInstallTests(unittest.TestCase):
    def install(self, order):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        manager = PluginManager(plugins_dir=temp.name, enabled=[])
        for name in order:
            self.assertEqual(manager.install_zip(str(archive_for(name))), name)
        self.assertFalse(manager.platforms)
        return manager

    def restart(self, previous, owners):
        # A real restart cannot inherit a module cached from a previous temporary ZIP.
        entries = {'ddm_plugin_' + p for p in (*SINGLES, 'global_live')}
        for name in tuple(sys.modules):
            if name.split('.')[0] in entries:
                del sys.modules[name]
        manager = PluginManager(plugins_dir=previous.plugins_dir, enabled=list(previous.enabled))
        manager.plugin_settings = deepcopy(previous.plugin_settings)
        try:
            manager.load()
            self.assertEqual(manager._platform_owner, owners, manager.skipped)
            self.assertEqual(set(manager.platforms), set(owners))
            disabled = {p for p in SINGLES if (Path(manager.plugins_dir) / p).exists()} - manager.enabled
            self.assertEqual({p for p, _ in manager.skipped}, disabled)
            for kind, owner in owners.items():
                platform = manager.platforms[kind]
                package = 'ddm_plugin_' + owner
                self.assertTrue(type(platform).__module__.startswith(package + '.'))
                self.assertEqual(platform.kind, kind)
                if kind == 'chzzk':
                    client = platform.danmaku_client('chzzk:' + 'a' * 32)
                    self.assertEqual(type(client).__module__, package + '.chzzk_danmaku')
                    self.assertFalse(client.isRunning())
                    client.stop()
                if kind == 'youtube':
                    self.assertEqual(platform.browser_login_url, 'https://www.youtube.com/signin')
                    self.assertEqual(hasattr(platform, '_metadata_lock'), owner == 'youtube_live')
        finally:
            manager.unload()
        return manager

    def test_single_pair_and_all_install_orders(self):
        for count in range(1, 4):
            for order in permutations(SINGLES, count):
                with self.subTest(order=order):
                    self.restart(self.install(order), {name[:-5]: name for name in order})

    def test_partial_migration_and_disabled_restart(self):
        for count in range(4):
            for index in range(count + 1):
                order = list(SINGLES[:count])
                order.insert(index, 'global_live')
                with self.subTest(order=order):
                    manager = self.install(order)
                    manager.enabled = {'global_live'}
                    manager.plugin_settings = {'global_live': {'show_platform_logo': False, 'private': True}}
                    owners = {k: k + '_live' if k + '_live' in order else 'global_live' for k in KINDS}
                    migrated = self.restart(manager, owners)
                    for name in SINGLES[:count]:
                        self.assertEqual(migrated.plugin_settings[name], {'show_platform_logo': False})
                        migrated.enabled = set(order) - {name}
                        after = self.restart(migrated, {k: p for k, p in owners.items() if p != name})
                        self.assertNotIn(name, after.enabled)
                        self.assertEqual(after.plugin_settings, migrated.plugin_settings)

    def test_only_own_protocols_and_runtime(self):
        for kind, name in zip(KINDS, SINGLES):
            with self.subTest(name=name), ZipFile(archive_for(name)) as archive:
                files = {Path(item).name for item in archive.namelist()}
                for other in set(KINDS) - {kind}:
                    self.assertFalse(any(f.startswith(other) for f in files))
                self.assertTrue({'public_hls.py', 'public_http.py', 'public_live.py'} <= files)
                if kind in ('twitch', 'youtube'):
                    self.assertTrue({kind + suffix for suffix in ('_accounts.py', '_oauth.py', '_rooms.py')} <= files)
                else:
                    self.assertTrue({'chzzk.py', 'chzzk_playback.py', 'chzzk_danmaku.py'} <= files)
                self.assertNotIn('web_accounts.py', files)
                self.assertEqual('account_common.py' in files, kind != 'chzzk')
                for module in ('youtube_adaptive.py', 'youtube_quality.py', 'youtube_playback.py'):
                    self.assertEqual(module in files, kind == 'youtube')
                self.assertEqual('youtube-provider.zip' in files, kind == 'youtube')

    def test_unload_detaches_logo_and_removal_survives_restart(self):
        app = QApplication.instance() or QApplication([])
        for name in SINGLES:
            with self.subTest(name=name):
                manager = self.install(SINGLES)
                window = QWidget()
                window.sidebar = SimpleNamespace(_sync_count=Mock(), _items=[])
                manager.window = window
                try:
                    manager.load()
                    self.assertFalse(manager.skipped)
                    plugins = list(manager.plugins)
                    self.assertEqual({p._logo_control.name for p in plugins},
                                     {p + '_show_platform_logo' for p in SINGLES})
                    for plugin in plugins:
                        self.assertIs(plugin._logo_control.parent(), window)
                finally:
                    manager.unload()
                    window.deleteLater()
                    app.sendPostedEvents(None, QEvent.DeferredDelete)
                self.assertTrue(all(p._logo_control is None and not p.context._active for p in plugins))
                self.assertTrue(manager.remove_plugin(name))
                self.restart(manager, {p[:-5]: p for p in SINGLES if p != name})

    def test_upgrade_and_interrupted_replacement(self):
        for name in SINGLES:
            for fail in (False, True):
                with self.subTest(name=name, fail=fail):
                    self.check_upgrade(name, fail)

    def check_upgrade(self, name, fail):
        manager = self.install(SINGLES)
        root = Path(manager.plugins_dir)
        target = root / name
        manifest = target / 'plugin.json'
        data = json.loads(manifest.read_bytes())
        version = data['version']
        data['version'] = '0.1'
        manifest.write_text(json.dumps(data), encoding='utf-8')
        manager.plugin_settings = {p: {'show_platform_logo': p == name} for p in SINGLES}
        settings = deepcopy(manager.plugin_settings)
        siblings = {p: snapshot(root / p) for p in SINGLES if p != name}
        plugin_updates.stage(manager, str(archive_for(name)), name, version)
        self.assertEqual(plugin_updates.pending_versions(manager), {name: version})
        marker = target / 'fixture.txt'
        marker.write_bytes(b'after staging')
        before = snapshot(target)
        if fail:
            move = plugin_updates.replace_directory

            def interrupt(source, destination):
                if destination == target and source.name == name:
                    raise OSError('fixture: replacement blocked')
                move(source, destination)

            with patch.object(plugin_updates, 'replace_directory', interrupt):
                plugin_updates.apply_pending(manager)
            self.assertEqual(manager.skipped[0][0], name + ':update')
            self.assertEqual(snapshot(target), before)
            self.assertEqual(plugin_updates.pending_versions(manager), {name: version})
        else:
            manager = self.restart(manager, {k: k + '_live' for k in KINDS})
            self.assertEqual(snapshot(root / '.updates' / (name + '.backup')), before)
            self.assertEqual(json.loads(manifest.read_bytes())['version'], version)
            self.assertEqual(marker.read_bytes(), b'after staging')
            self.assertFalse(plugin_updates.pending_versions(manager))
        self.assertEqual(manager.plugin_settings, settings)
        self.assertEqual({p: snapshot(root / p) for p in siblings}, siblings)


if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0], *remaining])
