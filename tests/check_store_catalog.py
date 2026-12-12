"""Offline contracts for the official store feed. No real credentials or plugin execution."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import textwrap
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import store_catalog as store


def fixture(pid='sample', version='1.0', *, preview=False, extra=None):
    manifest = dict(id=pid, name='测试', version=version, description='离线检查', author='Demo',
                    min_app_version='1.1')
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, 'w') as package:
        package.writestr(f'{pid}/plugin.json', json.dumps(manifest))
        package.writestr(f'{pid}/plugin.py', 'raise AssertionError("must not run")')
        if extra:
            package.writestr(extra, b'')
    tag = f"{pid.replace('_', '-')}-v{version}"
    release = dict(tag_name=tag, html_url=f'{store.BASE}/tag/{tag}', body='说明', published_at='2026-01-01T00:00:00Z',
                   draft=False, prerelease=preview, assets=[])
    data = {}
    def add(suffix, raw):
        name = f'{pid}-{version}{suffix}'
        url = f'{store.BASE}/download/{tag}/{name}'
        data[url] = raw
        asset = dict(name=name, browser_download_url=url, state='uploaded', size=len(raw),
                     digest='sha256:' + hashlib.sha256(raw).hexdigest())
        release['assets'].append(asset)
        return asset
    add('.zip', archive.getvalue())
    return release, data, add


def pair():
    stable, data, _ = fixture()
    preview, extra, _ = fixture(version='1.1-preview.1', preview=True)
    data.update(extra)
    return store.catalogs([stable, preview], data.__getitem__)


def sign(folder, *, wrong_key=False):
    # Ephemeral test pair, passed only to local subprocesses.
    script = """
        const {generateKeyPairSync} = require('node:crypto')
        const {privateKey} = generateKeyPairSync('ed25519')
        const {x, d} = privateKey.export({format:'jwk'})
        console.log(JSON.stringify([x,d].map(s=>Buffer.from(s,'base64url').toString('base64'))))
    """
    public, seed = json.loads(subprocess.check_output(['node', '-e', script]))
    env = dict(os.environ, DDM_STORE_ED25519_SEED=seed,
               DDM_STORE_ED25519_PUBLIC=base64.b64encode(bytes(32)).decode() if wrong_key else public)
    subprocess.run(['node', ROOT / 'tools/sign_store_catalog.mjs'], check=True, cwd=folder, env=env,
                   stderr=subprocess.PIPE)
    return public


class StoreCatalogTests(unittest.TestCase):
    def test_newest_per_id_and_channel_only(self):
        stable, data, _ = fixture(version='2.10')
        older = fixture(version='2.9')[0]
        preview, extra, _ = fixture(version='3.0-preview.2')
        data.update(extra)
        draft = dict(fixture(version='4.0')[0], draft=True)
        hidden = fixture(pid='domestic_live')[0]
        docs = store.catalogs([older, draft, hidden, preview, stable], data.__getitem__)
        self.assertEqual(docs['stable']['generated_at'], docs['preview']['generated_at'])
        self.assertEqual([r['tag_name'] for r in docs['stable']['releases']], [stable['tag_name']])
        self.assertCountEqual([r['tag_name'] for r in docs['preview']['releases']],
                              [stable['tag_name'], preview['tag_name']])
        self.assertTrue(next(r for r in docs['preview']['releases'] if 'preview' in r['tag_name'])['prerelease'])
        item = docs['stable']['releases'][0]['assets'][0]['catalog']
        self.assertEqual((item['id'], item['name'], item['author']), ('sample', '测试', 'Demo'))
        self.assertEqual(item['full_sha256'], stable['assets'][0]['digest'][7:])

    def test_only_verified_delta_is_advertised(self):
        release, data, add = fixture()
        delta = add('.delta.zip', b'patch')
        declared = dict(from_version='0.9', size=delta['size'], name=delta['name'], sha256=delta['digest'][7:])
        meta = dict(schema=1, id='sample', version='1.0', full_sha256=release['assets'][0]['digest'][7:], delta=declared)
        add('.meta.json', json.dumps(meta).encode())
        assets = store.catalogs([release], data.__getitem__)['stable']['releases'][0]['assets']
        self.assertEqual(assets[0]['catalog']['delta'], declared)
        self.assertEqual(len(assets), 3)
        delta['digest'] = 'sha256:' + '0' * 64
        with self.assertRaises(ValueError):
            store.catalogs([release], data.__getitem__)

    def test_empty_or_damaged_feed_never_overwrites_last_good_data(self):
        for changes in ({'digest': 'sha256:' + '0' * 64}, {'size': 0}, {'state': 'starter'},
                        {'browser_download_url': 'https://example.com/other.zip'}):
            release, data, _ = fixture()
            release['assets'][0].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                store.catalogs([release], data.__getitem__)
        for items in ([], [fixture(preview=True)[0]]):
            with self.assertRaises(ValueError):
                store.catalogs(items, lambda url: b'')
        bad, data, _ = fixture(extra='sample/../escape')
        with self.assertRaises(ValueError):
            store.catalogs([bad], data.__getitem__)

    def test_paginate_to_last_release(self):
        with patch.object(store, 'api', side_effect=[[{}] * 100, [{'last': True}]]) as api:
            self.assertEqual(list(store.releases())[-1], {'last': True})
        self.assertEqual(api.call_count, 2)
        self.assertTrue(api.call_args.args[0].endswith('&page=2'))

    def test_only_main_signs_and_only_the_data_branch_is_written(self):
        workflow = (ROOT / '.github/workflows/store-catalog.yml').read_text(encoding='utf-8')
        publish = (ROOT / '.github/workflows/publish-plugin.yml').read_text(encoding='utf-8')
        self.assertIn('workflows: ["' + publish.splitlines()[0].removeprefix('name: ') + '"]', workflow)
        self.assertIn("github.event.workflow_run.conclusion == 'success'", workflow)
        self.assertIn('ref: main', workflow)
        self.assertIn('persist-credentials: false', workflow)
        self.assertNotIn('download-artifact', workflow)
        self.assertEqual(workflow.count('secrets.DDM_STORE_ED25519_SEED'), 1)
        self.assertLess(workflow.index('tools/store_catalog.py'), workflow.index('secrets.DDM_STORE_ED25519_SEED'))
        self.assertIn('ref=refs/heads/store-catalog', workflow)
        self.assertIn('git push origin "$next:$ref"', workflow)
        self.assertNotIn('--force', workflow)

    def test_two_atomic_writes_to_a_local_bare_repository(self):
        workflow = (ROOT / '.github/workflows/store-catalog.yml').read_text(encoding='utf-8')
        script = textwrap.dedent(workflow.split('          gh auth setup-git\n', 1)[1])
        bash = 'bash'
        if sys.platform == 'win32':
            bash = Path(shutil.which('git')).parents[1] / 'bin/bash.exe'
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            def git(*args):
                return subprocess.check_output(['git', *args], cwd=root).decode().strip()
            git('init', '-q', '-b', 'main')
            git('init', '-q', '--bare', 'remote.git')
            git('remote', 'add', 'origin', './remote.git')
            store.write_payloads(root, pair())
            sign(root)
            for attempt in (1, 2):
                subprocess.run([bash, '-eu', '-c', script], cwd=root, check=True,
                               env=dict(os.environ, RUNNER_TEMP='.'), capture_output=True)
                ref = 'refs/remotes/origin/store-catalog'
                self.assertEqual(git('rev-list', '--count', ref), str(attempt))
                self.assertEqual(git('ls-tree', '-r', '--name-only', ref).splitlines(),
                                 ['catalog/preview.json', 'catalog/stable.json'])
                self.assertEqual(git('show', ref + ':catalog/stable.json'),
                                 (root / 'work/store/stable.json').read_text().strip())
                self.assertEqual(git('branch', '--show-current'), 'main')

    def test_signed_pair_and_key_guard(self):
        with tempfile.TemporaryDirectory() as temp:
            docs = pair()
            store.write_payloads(Path(temp), docs)
            with self.assertRaises(subprocess.CalledProcessError):
                sign(temp, wrong_key=True)
            public = sign(temp)
            for channel, expected in docs.items():
                envelope = json.loads((Path(temp) / 'work/store' / (channel + '.json')).read_bytes())
                payload = base64.b64decode(envelope['payload'], validate=True)
                self.assertEqual(json.loads(payload), expected)
                script = """
                    const {verify} = require('node:crypto')
                    const [x,signature] = process.argv.slice(1)
                    const key = {key:{kty:'OKP',crv:'Ed25519',x:Buffer.from(x,'base64').toString('base64url')},format:'jwk'}
                    if (!verify(null, require('fs').readFileSync(0),key,Buffer.from(signature,'base64'))) process.exit(1)
                """
                subprocess.run(['node', '-e', script, public, envelope['signature']], input=payload, check=True)


if __name__ == '__main__':
    unittest.main()
