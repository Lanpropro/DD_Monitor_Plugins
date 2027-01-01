"""Offline end-to-end release rehearsal with real Git refs and file assets."""
import argparse
import hashlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path
import shutil
import tempfile
from unittest.mock import patch
import zipfile

from check_community import ROOT, release as example
from community_release import prepare, release
from community_publish import catalog_ready
from community_risk import assess
from community_snapshot import commit_snapshot, git, snapshot, source_commit
import community_source as source
from store_catalog import BASE, catalogs, write_payloads
from check_store_catalog import sign, verify_pair


class Local:
    """Only replace remote I/O. No network, credentials, author imports or public refs."""
    def __init__(self, path):
        self.root = path
        self.releases = []
        self.events = []
        self.assets = {}
        git(path, 'init', '-q')
        git(path, 'config', 'core.autocrlf', 'false')
        for name in ('README.md', 'docs/README.md', 'docs/changes/README.md',
                     'docs/releases/README.md', 'docs/releases/sources.json', 'community/README.md',
                     '.github/ISSUE_TEMPLATE/1-bug.yml', '.github/ISSUE_TEMPLATE/2-feature.yml',
                     '.github/ISSUE_TEMPLATE/3-question.yml'):
            (path / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, path / name)
        (path / 'plugins').mkdir()
        (path / 'plugins' / 'placeholder').write_text('existing')
        git(path, 'add', '--', 'README.md', 'docs', 'community', '.github', 'plugins')
        git(path, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'base')
        git(path, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
        dev = commit_snapshot(path, 'HEAD', None, {'other-work': b'not for main'}, 'unrelated')
        self.update('develop', dev)

    def update(self, target, sha):
        git(self.root, 'update-ref', 'refs/remotes/origin/' + target, sha)

    def merge(self, number, sha):
        self.update('develop', sha)
        self.events.append('develop')

    def integrate(self, target, sha, branch):
        self.update(target, sha)
        self.events.append(branch)

    def refresh(self):
        pass

    def push_tag(self, tag):
        self.events.append(tag)

    def publish(self, entry, tag, archive, note):
        if self.releases and self.releases[-1]['tag_name'] == tag:
            return self.releases[-1]
        data = archive.read_bytes()
        url = f'{BASE}/download/{tag}/{archive.name}'
        self.assets[url] = data
        out = self.root / 'work' / 'packages'
        out.mkdir(parents=True, exist_ok=True)
        (out / archive.name).write_bytes(data)
        item = dict(id=1, name=archive.name, browser_download_url=url, state='uploaded',
                    digest='sha256:' + hashlib.sha256(data).hexdigest(), size=len(data))
        published = dict(id=len(self.releases)+1, tag_name=tag, html_url=f'{BASE}/tag/{tag}',
                         published_at='2026-12-19T00:00:00Z', updated_at='2026-12-19T00:00:00Z',
                         author={'login': 'fixture'}, body=note, assets=[item], draft=False, prerelease=False)
        self.releases.append(published)
        self.events.append('publish')
        return published

    def download(self, published, filename):
        return self.assets[published['assets'][0]['browser_download_url']]

    def catalog(self, published, archive, checked):
        docs = catalogs(self.releases, self.assets.__getitem__)
        assert docs['stable']['releases'][0]['tag_name'] == published['tag_name']
        write_payloads(self.root, docs)
        public = sign(self.root)
        verify_pair(self.root, docs, public)
        signed = (self.root / 'work/store/stable.json').read_bytes()
        assert catalog_ready(signed, checked, public)
        assert not catalog_ready(signed, dict(checked, tag='not-published'), public)
        self.events.append('signed-catalog')


def raises(fn):
    try:
        fn()
    except ValueError:
        return
    raise AssertionError('unsafe candidate accepted')


def exercise(root, releases, *, tracker_case=False):
    remote = Local(root)
    previous = None
    report = []
    for n, result in enumerate(releases, 1):
        entry, manifest, files = result
        pid, version = entry['id'], entry['version']
        base = git(root, 'rev-parse', 'origin/develop')
        git(root, 'checkout', '--detach', '-q', base)
        changes = snapshot(root, result, previous, base)
        common = git(root, 'merge-base', base, 'origin/main')
        shared = source_commit(root, common, pid, changes)
        head = commit_snapshot(root, base, pid, changes, 'review', shared=shared)
        branch = f'function/community/{pid}/v{version}'
        pr = dict(number=n, html_url=f'https://example.invalid/review/{n}', head=dict(ref=branch, sha=head))
        level = 'L2' if n == 4 else 'L1'
        risk = assess(result, previous, releases[n-2][2] if previous else {}, level)
        action = '' if risk.automatic else '/accept ' + head + ' fixture checked'
        start = len(remote.events)
        with patch('community_release.candidate', return_value=result), patch('community_release.policy', return_value=level):
            if n == 1:
                assert release(root, remote, pr, dry_run=False) is None
                raises(lambda: release(root, remote, pr, '/publish ' + head, 'admin', dry_run=False))
                raises(lambda: release(root, remote, pr, action, 'read', dry_run=False))
                altered = commit_snapshot(root, base, pid, dict(changes, **{'outside.txt': b'bad'}),
                                          'unexpected', shared=shared)
                raises(lambda: prepare(root, branch, altered, '/accept ' + altered + ' fake', 'admin'))
                with patch('community_release.candidate', return_value=(dict(entry, sha256='0'*64), manifest, files)):
                    raises(lambda: prepare(root, branch, head, action, 'admin'))
                assert not remote.events
            if n == 2:
                assert not risk.automatic
                assert release(root, remote, pr, dry_run=False) is None
            if n == 3:
                assert risk.automatic
            if n == 4:
                assert risk.requires_regression and not action
            # Even approved or automatically eligible candidates must have a fresh CE check.
            os.environ['CE_CHECKS'] = '{}'
            raises(lambda: release(root, remote, pr, action, 'write', dry_run=False))
            assert len(remote.events) == start
            checks = root / 'checks'
            checks.write_text('')
            os.environ['GITHUB_OUTPUT'] = str(checks)
            if tracker_case and n == 2:
                try:
                    release(root, remote, pr, action, 'write', probe=True)
                except ValueError as exc:
                    assert '请升级至支持本机互动接口' in str(exc), exc
                else:
                    raise AssertionError('DD轨迹 1.0.2 should fail on CE v1.1.4')
                assert not checks.read_bytes()
                raises(lambda: release(root, remote, pr, action, 'write', dry_run=False))
                assert len(remote.events) == start and len(remote.releases) == 1
                report.append(dict(version=version, risk=risk.risk, minimum=manifest['min_app_version'],
                                   blocked='on_load: 请升级至支持本机互动接口', events=[]))
                break
            release(root, remote, pr, probe=True, preview=True)
            receipts = dict(line.split('=') for line in checks.read_text().splitlines())
            if risk.requires_regression:
                assert len(receipts) == 2
                os.environ['CE_CHECKS'] = json.dumps({k: v for k, v in receipts.items() if k.startswith('ce_')})
                for command in ('', 'review ' + head, '/publish ' + head, '/accept ' + head + ' test evidence'):
                    raises(lambda: release(root, remote, pr, command, 'write', dry_run=False))
                    assert len(remote.events) == start
            os.environ['CE_CHECKS'] = json.dumps(receipts)
            assert len(remote.events) == start
            if n == 1:
                with patch.object(remote, 'download', return_value=b'bad'):
                    try:
                        release(root, remote, pr, action, 'write', dry_run=False)
                    except zipfile.BadZipFile:
                        pass
                    else:
                        raise AssertionError('tampered public asset accepted')
                    assert 'signed-catalog' not in remote.events
            info = release(root, remote, pr, action, 'write', dry_run=False)
            assert len(remote.releases) == n
            assert info['files'] == len(files)
            assert 'other-work' not in git(root, 'ls-tree', '--name-only', 'origin/main').splitlines()
            assert 'other-work' in git(root, 'ls-tree', '--name-only', 'origin/develop').splitlines()
            for ref in ('origin/main', 'origin/develop'):
                if risk.requires_regression:
                    assert 'L2 / yellow' in git(root, 'show', ref + ':docs/changes/' + pid + '.md')
                assert info['tag'] in git(root, 'show', ref + ':README.md')
                assert info['sha256'] in git(root, 'show', ref + ':docs/changes/' + pid + '.md')
                assert git(root, 'rev-parse', ref + ':plugins/' + pid) == git(root, 'rev-parse', shared + ':plugins/' + pid)
            print('Verified', pid, version, info['files'], risk.risk, flush=True)
            report.append(dict(version=version, risk=risk.risk, level=risk.level, reasons=risk.reasons,
                               automatic=risk.automatic, events=remote.events[start:], verified=info))
        previous = entry
    return report


def tracker(folder, version, ref):
    data = (folder / f'ddtracker-{version}.zip').read_bytes()
    repo = folder / 'upstream'
    tree = []
    listing = git(repo, 'ls-tree', '-rl', ref)
    for line in listing.splitlines():
        stat, name = line.split('\t')
        mode, kind, sha, size = stat.split()
        tree.append(dict(path=name, type=kind, mode=mode, sha=sha, size=int(size)))
    metadata = dict(full_name='laplace-dragon/DDTracker-CE', id=1499475071, has_issues=True,
                    private=False, archived=False)
    asset = dict(name=f'ddtracker-{version}.zip', size=len(data), digest='sha256:' + hashlib.sha256(data).hexdigest())
    item = dict(tag_name='v' + version, draft=False, prerelease=False, assets=[asset])
    commit = dict(sha=git(repo, 'rev-parse', ref), commit=dict(tree=dict(sha=git(repo, 'rev-parse', ref+'^{tree}'))))
    with patch.object(source, 'api', side_effect=[metadata, item, commit, dict(tree=tree, truncated=False)]), \
            patch.object(source.urllib.request, 'urlopen', return_value=io.BytesIO(data)):
        return source.candidate(metadata['full_name'], version)


def docs_only(result, version):
    entry, manifest, files = result
    new = dict(manifest, version=version)
    changed = dict(files)
    changed['plugin.json'] = files['plugin.json'].replace(
        ('"version": "' + entry['version'] + '"').encode(), ('"version": "' + version + '"').encode())
    changed['CHANGELOG.md'] += b'\nOffline documentation fixture\n'
    return dict(entry, version=version, commit='f'*40), new, changed


def tracker_probe(repo, archive, minimum, commit, *, regression):
    """Only for the two previously audited DDTracker trees, with a fresh CE data directory."""
    assert not regression
    with tempfile.TemporaryDirectory() as folder:
        home = Path(folder)
        data = subprocess.check_output(['git', 'archive', '--format=zip', commit, 'ddm', 'blivedm'], cwd=repo)
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            package.extractall(home)
        env = {k: os.environ[k] for k in ('PATH', 'SystemRoot', 'PYTHONPATH') if k in os.environ}
        env.update(QT_QPA_PLATFORM='offscreen', DDM_NO_SAVE='1', DDM_CHECK_MODE='offline', PYTHONUTF8='1',
                   HTTP_PROXY='http://127.0.0.1:9', HTTPS_PROXY='http://127.0.0.1:9')
        for key in ('LOCALAPPDATA', 'APPDATA', 'HOME', 'USERPROFILE', 'TEMP', 'TMP'):
            env[key] = folder
        result = subprocess.run([sys.executable, '-B', ROOT / 'tools/community_probe.py', home, archive, minimum],
                                cwd=home, env=env, capture_output=True, timeout=60, encoding='utf8')
        print(commit, result.stdout, result.stderr, flush=True)
        if result.returncode or 'CE load OK' not in result.stdout:
            raise ValueError(result.stderr)
        assert 'workspace_registered=True' in result.stdout


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tracker', type=Path)
    parser.add_argument('--host', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if args.tracker:
        if not args.host:
            parser.error('--tracker requires --host <CE git repository>')
        commits = {'1.1.2': '62adae49d76e033be771c4ef530134793d341800',
                   '1.1.4': '365c8aad0604895a4032b2ee9e49ba54ac05f811'}
        for version, commit in commits.items():
            assert git(args.host, 'rev-parse', 'v' + version + '^{commit}') == commit
        first = tracker(args.tracker, '1.0.1', '43c31c8c76fe593ef844a2e9103c01a46761dde4')
        second = tracker(args.tracker, '1.0.2', 'f58a150dce754ad52a389347fcfba98cfe174732')
    else:
        first, second = example(), example('1.1')
    with tempfile.TemporaryDirectory() as temp:
        repo = Path(temp)
        with patch.dict(os.environ), patch('community_host.stable_host') as stable, patch('community_host.sandbox') as probe:
            if args.tracker:
                stable.side_effect = commits.__getitem__
                probe.side_effect = lambda *a, **kw: tracker_probe(args.host, *a, **kw)
                result = exercise(repo, [first, second], tracker_case=True)
            else:
                stable.return_value = 'c' * 40
                third = docs_only(second, '1.2.999')
                fourth = docs_only(third, '1.3')
                fourth[2]['src/display.py'] = b'def format_score(score): return str(score)\n'
                result = exercise(repo, [first, second, third, fourth])
        if args.output:
            args.output.mkdir(exist_ok=False, parents=True)
            shutil.copytree(repo / 'work', args.output / 'work')
            (args.output / 'report.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf8')
        print('PASS', [(item['version'], item.get('blocked', item['risk'])) for item in result])
