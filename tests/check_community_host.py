"""Offline tests for minimum CE resolution, approval and probe isolation."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from check_community import ROOT, release
import community_host as host
from community_release import release as publish

SHA = 'a' * 40
STABLE = dict(tag_name='v1.1.4', draft=False, prerelease=False, published_at='2026-12-17')


class MinimumTests(unittest.TestCase):
    @patch.object(host, 'api')
    def test_official_release_and_annotated_tag(self, api):
        commit = dict(object=dict(type='commit', sha=SHA))
        for responses in ([STABLE, commit], [STABLE, dict(object=dict(type='tag', sha='c'*40)), commit]):
            api.reset_mock()
            api.side_effect = responses
            self.assertEqual(host.stable_host('1.1.4'), SHA)
            self.assertEqual(api.call_args_list[0].args[0], 'repos/Lanpropro/DD_Monitor_CE/releases/tags/v1.1.4')
            self.assertTrue(api.call_args_list[1].args[0].endswith('/git/ref/tags/v1.1.4'))

    @patch.object(host, 'api')
    def test_no_fallback_to_latest_or_develop(self, api):
        for bad in [dict(draft=True), dict(prerelease=True), dict(tag_name='v1.1.5'), dict(published_at=None)]:
            api.return_value = dict(STABLE, **bad)
            with self.assertRaises(ValueError):
                host.stable_host('1.1.4')
        api.side_effect = FileNotFoundError()
        with self.assertRaises(FileNotFoundError):
            host.stable_host('1.1.5')
        with self.assertRaises(ValueError):
            host.stable_host('develop')

    @patch.object(host, 'stable_host', return_value=SHA)
    @patch.object(host, 'sandbox')
    def test_receipts_bound_to_candidate_and_host(self, sandbox, resolve):
        entry = release()[0]
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ):
            output = Path(tmp) / 'checks'
            os.environ.update(GITHUB_OUTPUT=str(output), CE_CHECKS='{}')
            host.check_host(SHA, entry, '1.1.4', 'zip', probe=True)
            with self.assertRaises(ValueError):
                host.check_host(SHA, entry, '1.1.4', 'zip', probe=False)
            os.environ['CE_CHECKS'] = json.dumps(dict([output.read_text().strip().split('=')]))
            host.check_host(SHA, entry, '1.1.4', 'zip', probe=False)
            for head, item, version in [('b'*40, entry, '1.1.4'), (SHA, dict(entry, sha256='b'*64), '1.1.4'),
                                        (SHA, entry, '1.1.3')]:
                with self.assertRaises(ValueError):
                    host.check_host(head, item, version, 'zip', probe=False)
            resolve.return_value = 'b'*40
            with self.assertRaises(ValueError):
                host.check_host(SHA, entry, '1.1.4', 'zip', probe=False)
            sandbox.assert_called_once()

    @patch.object(host, 'stable_host', return_value=SHA)
    @patch.object(host, 'sandbox')
    def test_l2_needs_both_checks_from_this_attempt(self, sandbox, resolve):
        entry = release()[0]
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ):
            output = Path(tmp) / 'checks'
            os.environ.update(GITHUB_OUTPUT=str(output), GITHUB_RUN_ID='120', GITHUB_RUN_ATTEMPT='1')
            args = (SHA, entry, '1.1.4', 'zip')
            host.check_host(*args, probe=True, regression=True)
            sandbox.assert_called_once_with('zip', '1.1.4', SHA, regression=True)
            checks = dict(line.split('=') for line in output.read_text().splitlines())
            self.assertEqual({k.split('_')[0] for k in checks}, {'ce', 'l2'})
            for key in checks:
                for status in [None, 'skipped', 'failed']:
                    os.environ['CE_CHECKS'] = json.dumps({**checks, key: status})
                    with self.assertRaises(ValueError):
                        host.check_host(*args, probe=False, regression=True)
            os.environ['CE_CHECKS'] = json.dumps(checks)
            host.check_host(*args, probe=False, regression=True)
            os.environ['GITHUB_RUN_ATTEMPT'] = '2'
            with self.assertRaises(ValueError):
                host.check_host(*args, probe=False, regression=True)

    @patch.object(host, 'stable_host', return_value=SHA)
    @patch.object(host, 'sandbox')
    def test_failure_never_writes_a_receipt(self, sandbox, resolve):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ):
            output = Path(tmp) / 'checks'
            os.environ['GITHUB_OUTPUT'] = str(output)
            for error in [ValueError('on_load'), subprocess.TimeoutExpired('probe', 60)]:
                sandbox.side_effect = error
                with self.assertRaises(type(error)):
                    host.check_host(SHA, release()[0], '1.1.4', 'zip', probe=True, regression=True)
                self.assertFalse(output.exists())

    def test_preview_never_writes(self):
        for flags in [dict(preview=True), dict(probe=True)]:
            with self.assertRaisesRegex(ValueError, '不能执行发布'):
                publish(None, None, {}, dry_run=False, **flags)

    def test_workflow_boundary(self):
        workflow = (ROOT / '.github/workflows/community-release.yml').read_text('utf8')
        probe, publisher = workflow.split('\n  publish:')
        self.assertIn('persist-credentials: false', probe)
        self.assertIn('--probe', probe)
        self.assertNotIn(': write', probe)
        self.assertNotIn('--probe', publisher)
        self.assertIn('needs.compatibility.outputs.checks', publisher)


@unittest.skipUnless(os.environ.get('DDM_TEST_MINIMUM_CE') == '1', 'requires GitHub and Docker')
class ContainerTests(unittest.TestCase):
    def test_real_store_and_gui_load(self):
        commit = host.stable_host('1.1.4')
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / 'sample_test-1.0.zip'
            manifest = dict(release()[1], min_app_version='1.1.4')
            for failure in ('', 'install', 'reload', 'unload'):
                with zipfile.ZipFile(archive, 'w') as package:
                    package.writestr('sample_test/plugin.json', json.dumps(manifest))
                    package.writestr('sample_test/plugin.py', """
from ddm.plugins import Plugin
import os
from pathlib import Path
failure = %r
class TestPlugin(Plugin):
    def on_load(self, context):
        assert context.window is not None and 'GH_TOKEN' not in os.environ
        if failure == 'install':
            raise RuntimeError('incompatible CE')
        if failure == 'reload' and Path('loaded').exists():
            raise RuntimeError('reload failed')
        Path('loaded').touch()
    def on_unload(self):
        if failure == 'unload':
            raise RuntimeError('unload failed')
plugin = TestPlugin()
""" % failure)
                if not failure:
                    host.sandbox(archive, '1.1.4', commit, regression=True)
                else:
                    message = 'incompatible CE' if failure == 'install' else failure + ' failed'
                    with self.assertRaisesRegex(ValueError, message):
                        host.sandbox(archive, '1.1.4', commit, regression=True)


if __name__ == '__main__':
    unittest.main()
