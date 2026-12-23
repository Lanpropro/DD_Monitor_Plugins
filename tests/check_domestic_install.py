"""Offline install matrix for the three domestic ZIPs. All plugin data is temporary."""
from copy import deepcopy
from importlib import import_module
from zipfile import ZipFile
from PySide6.QtWidgets import QApplication, QWidget
import json
from itertools import permutations
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from check_platform_packages import archive_for, remaining
from ddm import plugin_updates
from ddm.plugins import PluginManager

KINDS = ('huya', 'douyu', 'douyin')
SINGLES = tuple(kind + '_live' for kind in KINDS)


def snapshot(folder):
    return {p.relative_to(folder): p.read_bytes() for p in folder.rglob('*')
            if p.is_file() and '__pycache__' not in p.parts}


class DomesticInstallTests(unittest.TestCase):
    def install(self, order):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        manager = PluginManager(plugins_dir=temp.name, enabled=[])
        manager.plugin_settings = {'domestic_live': {'show_platform_logo': False,
                                   'douyin_room_owners': {'douyin:12345': '98765'}}}
        for name in order:
            self.assertEqual(manager.install_zip(str(archive_for(name))), name)
        return manager

    def restart(self, previous, kinds):
        manager = PluginManager(plugins_dir=previous.plugins_dir, enabled=list(previous.enabled))
        manager.plugin_settings = deepcopy(previous.plugin_settings)
        try:
            manager.load()
            self.assertEqual(manager._platform_owner, {kind: kind + '_live' for kind in kinds})
            disabled = {p for p in SINGLES if (Path(manager.plugins_dir) / p).exists()} - set(manager.enabled)
            self.assertEqual({p for p, _ in manager.skipped}, disabled)
            for kind in kinds:
                entry = 'ddm_plugin_' + kind + '_live'
                plugin = sys.modules[entry].plugin
                self.assertIs(plugin.platform, manager.platforms[kind])
                self.assertTrue(plugin._interaction.composer_class.__module__.startswith(entry + '.'))
                for other in set(KINDS) - {kind}:
                    self.assertNotIn(entry + '.' + other + '_platform', sys.modules)
        finally:
            manager.unload()
        return manager

    def test_only_own_controls_and_dependencies(self):
        app = QApplication.instance() or QApplication([])
        modules = {
            'douyu': {'douyu_input', 'douyu_gifts', 'douyu_gift_models', 'douyu_accounts', 'douyu_playback'},
            'huya': {'huya_composer', 'huya_accounts', 'huya_playback'},
            'douyin': {'douyin_composer', 'douyin_browser', 'douyin_emoticons',
                       'douyin_accounts', 'douyin_rooms', 'douyin_playback'},
        }
        for kind in KINDS:
            name = kind + '_live'
            with self.subTest(kind=kind), ZipFile(archive_for(name)) as archive:
                files = {Path(path).stem for path in archive.namelist()}
                self.assertEqual(files & set.union(*modules.values()), modules[kind])
                manager = self.install([name])
                try:
                    manager.load()
                    entry = 'ddm_plugin_' + name
                    owner = sys.modules[entry].plugin._interaction
                    cls = owner.composer_class
                    self.assertEqual(cls.__bases__, (import_module(entry + '.interaction_composer').TextComposer,))
                    self.assertIs(cls, getattr(import_module(entry + '.douyu_composer'), cls.__name__))
                    parent = QWidget()
                    widget = cls(owner, parent)
                    self.assertIs(widget.parent(), parent)
                    self.assertIs(widget.identity_timer.parent(), widget)
                    self.assertEqual(widget.identity_timer.interval(), 250)
                    self.assertEqual(hasattr(widget, 'gifts'), kind == 'douyu')
                    self.assertEqual(hasattr(widget, 'emote_button'), kind == 'douyin')
                    widget.shutdown()
                    self.assertFalse(widget.identity_timer.isActive())
                    parent.deleteLater()
                    app.processEvents()
                finally:
                    manager.unload()

    def test_single_pairs_and_all_orders(self):
        for count in range(1, 4):
            for kinds in permutations(KINDS, count):
                with self.subTest(kinds=kinds):
                    manager = self.install([k + '_live' for k in kinds])
                    self.restart(manager, kinds)

    def test_migration_and_disabled_restart(self):
        for index in range(4):
            order = list(SINGLES)
            order.insert(index, 'domestic_live')
            with self.subTest(order=order):
                manager = self.install(order)
                # Restore a pre-split settings file, before inherit_settings ran.
                manager.plugin_settings = {'domestic_live': manager.plugin_settings['domestic_live']}
                manager.enabled = {'domestic_live'}
                migrated = self.restart(manager, KINDS)
                settings = migrated.plugin_settings
                for name in SINGLES:
                    self.assertFalse(settings[name]['show_platform_logo'])
                    self.assertEqual(settings[name].get('douyin_room_owners'),
                                     {'douyin:12345': '98765'} if name == 'douyin_live' else None)
                    migrated.enabled = set(order) - {name}
                    after = self.restart(migrated, [k for k in KINDS if k + '_live' != name])
                    self.assertEqual(after.plugin_settings, settings)
                    self.assertNotIn(name, after.enabled)

    def test_one_upgrade_and_failed_swap_restore(self):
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
        before = {p: snapshot(root / p) for p in SINGLES}
        plugin_updates.stage(manager, str(archive_for(name)), name, version)
        self.assertEqual(plugin_updates.pending_versions(manager), {name: version})
        marker = target / 'fixture.txt'
        marker.write_bytes(b'written after staging')
        old = snapshot(target)
        if fail:
            move = plugin_updates.replace_directory

            def fail_install(source, destination):
                if destination == target and source.name == name:
                    raise OSError('fixture: replacement blocked')
                move(source, destination)

            with patch.object(plugin_updates, 'replace_directory', fail_install):
                plugin_updates.apply_pending(manager)
            self.assertEqual(manager.skipped[0][0], name + ':update')
            self.assertEqual(snapshot(target), old)
            self.assertEqual(plugin_updates.pending_versions(manager), {name: version})
        else:
            manager = self.restart(manager, KINDS)
            self.assertEqual(snapshot(root / '.updates' / (name + '.backup')), old)
            self.assertEqual(json.loads(manifest.read_bytes())['version'], version)
            self.assertEqual(marker.read_bytes(), b'written after staging')
            self.assertFalse(plugin_updates.pending_versions(manager))
        self.assertEqual(manager.plugin_settings, settings)
        for other in set(SINGLES) - {name}:
            self.assertEqual(snapshot(root / other), before[other])


if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0], *remaining])
