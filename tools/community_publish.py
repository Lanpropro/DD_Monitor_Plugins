"""GitHub transport for the official community release workflow (trusted main only)."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import time
import urllib.request

from community_release import release, require
from community_review import API, MARKER, OFFICIAL
from community_snapshot import git
from community_source import api, MAX_BYTES
from store_catalog import BASE, catalogs
from verify_plugin_release import verify

ROOT = Path(__file__).resolve().parents[1]


def gh(*args, **data):
    raw = subprocess.check_output(['gh', *args] + (['--input', '-'] if data else []),
                                  input=json.dumps(data).encode() if data else None)
    return json.loads(raw) if raw.strip() else None


def pages(path):
    batches = gh('api', '--paginate', '--slurp', path)
    return [item for batch in batches for item in batch]


def check_runs(sha):
    # Bot pushes can have no workflow run. Never ignore a pending or failed one.
    for attempt in range(25):
        batches = gh('api', '--paginate', '--slurp', f'{API}/commits/{sha}/check-runs?per_page=100')
        pending = False
        for batch in batches:
            for check in batch['check_runs']:
                if check['status'] != 'completed':
                    pending = True
                else:
                    require(check['conclusion'] in ('success', 'neutral', 'skipped'),
                            '提交检查失败，请查看候选的 Checks')
        if not pending:
            return
        if attempt < 24:
            time.sleep(5)
    raise ValueError('提交检查尚未完成，请在通过后重试')


class GitHub:
    def refresh(self):
        git(ROOT, 'fetch', '--no-tags', 'origin', 'refs/heads/main:refs/remotes/origin/main',
            'refs/heads/develop:refs/remotes/origin/develop')

    def check_policy(self):
        # An older run may be queued while the maintainer pauses or demotes a plugin.
        self.refresh()
        path = ':tools/community_policy.json'
        require(git(ROOT, 'rev-parse', 'HEAD' + path) == git(ROOT, 'rev-parse', 'origin/main' + path),
                '社区发布分级已变化，请从最新 main 重新检查')

    def merge(self, number, sha, target='develop'):
        # GitHub can report the PR's original base SHA long after the branch advances.
        base = git(ROOT, 'rev-parse', 'origin/' + target)
        path = f'{API}/pulls/{number}'
        pr = api(path)
        require(pr['head']['sha'] == sha and pr['state'] == 'open' and pr['base']['ref'] == target,
                'PR 已更新、改向或关闭')
        if pr['draft']:
            subprocess.run(['gh', 'pr', 'ready', str(number), '--repo', OFFICIAL], check=True)
        # A just-created PR may not yet have its mergeability result.
        for _ in range(12):
            if api(path)['mergeable'] is not None:
                break
            time.sleep(2)
        check_runs(sha)
        current = api(path)
        if target == 'develop' and (current.get('body') or '').startswith(MARKER):
            approved(pages(path + '/reviews?per_page=100'), sha)
        self.check_policy()
        require(current['base']['ref'] == target and git(ROOT, 'rev-parse', 'origin/' + target) == base,
                '集成基线已变化，请重新检查')
        result = gh('api', '-X', 'PUT', path + '/merge', sha=sha, merge_method='merge')
        require(result.get('merged'), '分支保护或冲突阻止合并')

    def integrate(self, target, commit, branch):
        ref = 'refs/heads/' + branch
        current = git(ROOT, 'ls-remote', '--heads', 'origin', ref)
        if current:
            git(ROOT, 'fetch', '--no-tags', 'origin', ref)
            require(git(ROOT, 'rev-parse', 'FETCH_HEAD^{tree}') == git(ROOT, 'rev-parse', commit + '^{tree}')
                    and git(ROOT, 'show', '-s', '--format=%P', 'FETCH_HEAD') ==
                    git(ROOT, 'show', '-s', '--format=%P', commit), '已有发布分支，请核对差异')
            commit = git(ROOT, 'rev-parse', 'FETCH_HEAD')
        else:
            git(ROOT, 'push', 'origin', f'{commit}:{ref}')
        existing = api(f'{API}/pulls?state=all&base={target}&head=Lanpropro:{branch}')
        if existing:
            pr, = existing
        else:
            pr = api(API + '/pulls', dict(base=target, head=branch, title='[社区插件] ' + branch,
                                         body='由已核验的社区候选生成，仅集成本次插件或同步发布记录。'))
        self.merge(pr['number'], commit, target)
        self.refresh()
        git(ROOT, 'merge-base', '--is-ancestor', commit, 'origin/' + target)

    def push_tag(self, tag):
        git(ROOT, 'push', 'origin', 'refs/tags/' + tag)

    def publish(self, entry, tag, archive, note):
        items = [x for x in pages(API + '/releases?per_page=100') if x['tag_name'] == tag]
        if not items:
            draft = api(API + '/releases', dict(tag_name=tag, name=entry['name'] + ' v' + entry['version'],
                                                body=note, draft=True, prerelease=False))
        else:
            draft, = items
        require(draft['body'].strip() == note and not draft['prerelease'], '草稿内容不符')
        if not draft['draft']:
            return draft
        path = API + '/releases/' + str(draft['id'])
        if not draft['assets']:
            subprocess.run(['gh', 'release', 'upload', tag, str(archive), '--repo', OFFICIAL], check=True)
        draft = api(path)
        asset, = draft['assets']
        require(draft['draft'] and asset['name'] == archive.name and draft['body'].strip() == note,
                '草稿附件或正文被修改')
        raw = subprocess.check_output(['gh', 'api', '-H', 'Accept: application/octet-stream',
                                       API + '/releases/assets/' + str(asset['id'])])
        # Rebuilding a ZIP on a retry can change container timestamps.
        archive.write_bytes(raw)
        verify(ROOT, entry['id'], tag, archive)
        current = api(path)
        require(current['draft'] and current['body'].strip() == note and not current['prerelease']
                and current['tag_name'] == tag and [a['id'] for a in current['assets']] == [asset['id']],
                '附件核验期间草稿发生变化')
        return gh('api', '-X', 'PATCH', path, draft=False)

    def download(self, published, filename):
        asset, = published['assets']
        tag = published['tag_name']
        url = f'{BASE}/download/{tag}/{filename}'
        require(asset['browser_download_url'] == url, '非官方附件')
        with urllib.request.urlopen(url, timeout=45) as response:
            return response.read(MAX_BYTES + 1)

    def catalog(self, published, archive, checked):
        docs = catalogs([published], lambda url: archive.read_bytes())
        record, = docs['stable']['releases']
        require(record['assets'][0]['digest'] == 'sha256:' + checked['sha256'], '商店记录不符')
        # Signing remains in the existing isolated workflow on main.
        subprocess.run(['gh', 'workflow', 'run', 'store-catalog.yml', '--ref', 'main',
                        '--repo', OFFICIAL], check=True)
        for _ in range(30):
            time.sleep(10)
            git(ROOT, 'fetch', '--no-tags', 'origin', 'refs/heads/store-catalog')
            signed = subprocess.check_output(['git', 'show', 'FETCH_HEAD:catalog/stable.json'], cwd=ROOT)
            if catalog_ready(signed, checked, os.environ['CATALOG_PUBLIC']):
                return
        raise TimeoutError('商店目录尚未同步，检查签名工作流后重试')


def catalog_ready(data, checked, public):
    result = subprocess.run(['node', ROOT / 'tools/check_community_catalog.mjs', public,
                             checked['tag'], checked['sha256']], input=data)
    if result.returncode == 2:
        return False
    result.check_returncode()
    return True


def approved(reviews, sha):
    latest = {}
    for review in reviews:
        if review['state'] in ('APPROVED', 'CHANGES_REQUESTED', 'DISMISSED'):
            latest[review['user']['login']] = review
    accepted = False
    for user, review in latest.items():
        permission = api(f'{API}/collaborators/{user}/permission')['permission']
        if permission not in ('admin', 'maintain', 'write'):
            continue
        require(review['state'] != 'CHANGES_REQUESTED', '维护者要求修改，暂停发布')
        if review['state'] == 'APPROVED' and review['commit_id'] == sha:
            accepted = True
    return accepted


def run(number, command, permission, dry_run, *, probe=False, preview=False):
    pr = api(f'{API}/pulls/{number}')
    require(pr['head']['repo']['full_name'] == OFFICIAL and (pr.get('body') or '').startswith(MARKER)
            and pr['base']['ref'] == 'develop' and pr['user']['login'] == 'github-actions[bot]'
            and (pr['state'] == 'open' or pr['merged']),
            '只处理官方机器人的审核 PR')
    ref = 'refs/pull/' + str(number) + '/head'
    git(ROOT, 'fetch', '--no-tags', 'origin', ref)
    require(git(ROOT, 'rev-parse', 'FETCH_HEAD') == pr['head']['sha'], '审核提交已变化')
    if not pr['merged']:
        reviews = pages(f'{API}/pulls/{number}/reviews?per_page=100')
        approval = approved(reviews, pr['head']['sha'])
        if approval and not command:
            command, permission = 'review ' + pr['head']['sha'], 'write'
    print(f'PR #{number} {pr["head"]["sha"]}')
    remote = GitHub()
    if not dry_run:
        remote.check_policy()
    return release(ROOT, remote, pr, command, permission, dry_run=dry_run, probe=probe, preview=preview)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--execute', action='store_true')
    mode.add_argument('--probe', action='store_true')
    args = parser.parse_args()
    require(os.environ.get('GITHUB_REPOSITORY') == OFFICIAL and os.environ.get('GITHUB_REF') == 'refs/heads/main',
            '仅限官方 main 工作流')
    event = json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_bytes())
    if 'comment' in event:
        user = event['comment']['user']['login']
        permission = api(f'{API}/collaborators/{user}/permission')['permission']
        require(permission in ('admin', 'maintain', 'write'), '无批准权限')
        run(event['issue']['number'], event['comment']['body'].strip(), permission, not args.execute, probe=args.probe)
        return
    if event.get('inputs', {}).get('number'):
        run(int(event['inputs']['number']), '', '', not args.execute, probe=args.probe,
            preview=not args.execute)
        return
    failed = []
    for pr in pages(API + '/pulls?base=develop&state=open&per_page=100'):
        if ((pr.get('body') or '').startswith(MARKER) and pr['head']['ref'].startswith('function/community/')
                and pr['user']['login'] == 'github-actions[bot]'):
            try:
                run(pr['number'], '', '', not args.execute, probe=args.probe)
            except Exception as exc:
                print(pr['number'], type(exc).__name__, str(exc)[:300])
                failed.append(pr['number'])
    # The publish job independently rejects each missing receipt. Keep other PRs eligible.
    if failed and not args.probe:
        raise SystemExit(f'需检查审核 PR {failed}')


if __name__ == '__main__':
    main()
