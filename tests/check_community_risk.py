"""Policy tests use verified file maps, never import a submitted module."""
import json
from pathlib import Path
import tempfile
import unittest

from check_community import release
from community_risk import assess, authorize, policy


class RiskTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.previous, _, cls.old = release()
        cls.entry, cls.manifest, files = release('1.1', cls.previous)
        cls.files = dict(cls.old, **{'plugin.json': files['plugin.json']})

    def classify(self, extra=None, **fields):
        manifest = dict(self.manifest, **fields)
        files = {**self.files, 'plugin.json': json.dumps(manifest).encode(), **(extra or {})}
        return assess((self.entry, manifest, files), self.previous, self.old)

    def test_only_root_docs_and_literal_version_are_automatic(self):
        self.assertTrue(self.classify().automatic)
        self.assertTrue(self.classify({'README.md': b'notes', 'CHANGELOG.md': b'notes'}).automatic)
        for name in ['src/README.md', 'assets/site.html', 'icon.png', 'LICENSE', 'NOTICE.md', 'src/a.py']:
            self.assertFalse(self.classify({name: b'123'}).automatic)
        self.assertFalse(self.classify(description='new').automatic)
        self.assertFalse(self.classify({'plugin.json': self.files['plugin.json'] + b' '}).automatic)
        self.assertFalse(assess(release('1.1', self.previous), self.previous, self.old).automatic)
        self.assertEqual(assess(release(), None, {}).level, 'L0')

    def test_code_requires_bound_approval_even_for_trusted_plugins(self):
        result = self.classify({'src/ui.py': b'dialog.exec()'})
        self.assertEqual(result.risk, 'yellow')
        sha = 'c' * 40
        self.assertIsNone(authorize(result, sha, '', 'admin'))
        for permission, pin in [('read', sha), ('admin', 'd' * 40)]:
            with self.assertRaises(ValueError):
                authorize(result, sha, '/publish ' + pin, permission)
        self.assertTrue(authorize(result, sha, '/publish ' + sha, 'write'))
        for field in ['permissions', 'host_capabilities', 'dependencies', 'min_app_version']:
            decision = self.classify(**{field: ['changed']})
            self.assertEqual(decision.risk, 'orange')
            with self.assertRaises(ValueError):
                authorize(decision, sha, '/publish ' + sha, 'admin')
            self.assertTrue(authorize(decision, sha, '/accept ' + sha + ' 已核对变更', 'admin'))
        for code in [b'import subprocess', b'from urllib import request', b'open("a")', b'os.environ']:
            self.assertEqual(self.classify({'src/tool.py': code}).risk, 'orange')

    def test_block_is_not_overridable(self):
        for changes in [{'src/a.py': b'eval(value)'}, {'src/a.py': b'if'}, {'src/tool.dll': b'bin'}]:
            decision = self.classify(changes)
            self.assertEqual(decision.risk, 'red')
            with self.assertRaises(ValueError):
                authorize(decision, 'sha', '/accept sha approved', 'admin')

    def test_level_and_pause_are_official_only(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'policy.json'
            for level, repo, paused in [('L2', 123, True), ('L3', 123, False), ('L2', 321, False)]:
                path.write_text(json.dumps({'sample_test': dict(level=level, repository_id=repo, paused=paused)}))
                with self.assertRaises(ValueError):
                    policy('sample_test', self.entry, path)
            path.write_text('{"sample_test":{"level":"L2","repository_id":123}}')
            self.assertEqual(policy('sample_test', self.entry, path), 'L2')
            result = assess(release('1.1', self.previous), self.previous, self.old, 'L2')
            self.assertFalse(result.automatic)


if __name__ == '__main__':
    unittest.main()
