"""Open draft reviews for first submissions and newer stable author releases."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from community_host import stable_host, HOST
from community_source import api, application, candidate
from community_snapshot import git, snapshot, commit_snapshot, source_commit, package_at
from community_risk import assess, policy

MARKER = '<!-- ddm-community-release-v1 -->'
OFFICIAL = 'Lanpropro/DD_Monitor_Plugins'
API = 'repos/' + OFFICIAL


def review_body(root, result, previous, issue, decision, sha):
    entry, manifest, _ = result
    pid = entry['id']
    url = 'https://github.com/' + entry['repository']
    old = json.loads((root / 'plugins' / pid / 'plugin.json').read_bytes()) if previous else {}
    lines = [MARKER, f"## 社区插件 {pid} v{entry['version']}", '']
    if issue:
        lines.append(f'收录申请及人工验收步骤见 #{issue}。')
    if previous:
        lines.append(f"[上游改动]({url}/compare/{previous['commit']}...{entry['commit']})")
    lines.extend([f"[固定源码]({url}/tree/{entry['commit']}) · [更新说明]({url}/blob/{entry['commit']}/CHANGELOG.md)"
                  f" · [作者反馈]({entry['issues']}) · [作者候选]({url}/releases/tag/v{entry['version']})",
                  '', f"已核对上游 ZIP 与标签文件，{entry['size']} 字节，SHA-256 `{entry['sha256']}`。",
                  '', '| 清单 | 原版本 | 候选 |', '| --- | --- | --- |'])

    def display(source, key):
        value = json.dumps(source.get(key, '—'), ensure_ascii=False)
        return value[:600].replace(chr(96), 'ˋ').replace('|', '｜').replace('@', '＠')

    for key in ('version', 'min_app_version', 'host_capabilities', 'permissions', 'dependencies'):
        lines.append(f'| {key} | `{display(old, key)}` | `{display(manifest, key)}` |')
    minimum = manifest['min_app_version']
    lines += ['', decision.summary(), '', '权限与依赖为作者声明。静态检查不执行作者代码。',
              f'合并前必须在[最低正式版 CE v{minimum}](https://github.com/{HOST}/releases/tag/v{minimum})'
              '通过离屏商店安装及加载检查。可指定本 PR 编号手动预检，批准不能跳过此项。']
    if decision.risk == 'orange':
        lines += ['- [ ] 核对源码差异、权限、兼容性和再分发许可',
                  '- [ ] 隔离安装、功能、升级、禁用与卸载测试',
                  '- [ ] 确认验收记录与发布说明']
        lines.append(f'人工验收通过后，由维护者评论 `/accept {sha} 验收记录或链接` 批准此提交并发布。')
    elif decision.risk == 'yellow':
        lines.append(f'维护者可在 GitHub 批准此提交，定时任务会继续发布。也可评论 `/publish {sha}` 批准此提交并发布。')
    elif decision.automatic:
        lines.append('发布自动化启用后再次核验并自动发布。')
    return '\n'.join(lines)


def propose(root, result, previous=None, issue=None, dry_run=False):
    entry = result[0]
    pid, version = entry['id'], entry['version']
    base = git(root, 'rev-parse', 'HEAD')
    changes = snapshot(root, result, previous, base)
    prefix = f'function/community/{pid}/'
    branch = prefix + 'v' + version
    title = f'[社区插件] {pid} ' + (f"{previous['version']} → " if previous else '首次收录 ') + 'v' + version
    decision = assess(result, previous, package_at(root, base, pid), policy(pid, entry))
    if decision.risk == 'red':
        raise ValueError('阻止发布：' + '、'.join(decision.reasons))
    if dry_run:
        stable_host(result[1]['min_app_version'])
        print(title, review_body(root, result, previous, issue, decision, '预检'), sep='\n')
        return '校验完成，仅预检'
    existing = api(f'{API}/pulls?state=all&head=Lanpropro:{branch}&base=develop')
    if existing:
        return '该版本已有审核记录 ' + existing[0]['html_url']
    opened = api(f'{API}/pulls?state=open&base=develop&per_page=100')
    for pr in opened:
        if pr['head']['ref'].startswith(prefix) and pr['head']['repo'] and pr['head']['repo']['full_name'] == OFFICIAL:
            return '请先处理正在审核的候选 ' + pr['html_url']
    stable_host(result[1]['min_app_version'])
    common = git(root, 'merge-base', base, 'origin/main')
    shared = source_commit(root, common, pid, changes)
    commit = commit_snapshot(root, base, pid, changes, title, shared=shared)
    ref = 'refs/heads/' + branch
    if git(root, 'ls-remote', '--heads', 'origin', ref):
        # Retry after a successful push followed by a failed PR API call.
        git(root, 'fetch', '--no-tags', 'origin', ref)
        if git(root, 'rev-parse', 'FETCH_HEAD^{tree}') != git(root, 'rev-parse', commit + '^{tree}'):
            raise ValueError('同名审核分支已有其他内容，请维护者核对后重试')
        commit = git(root, 'rev-parse', 'FETCH_HEAD')
    else:
        git(root, 'push', 'origin', f'{commit}:{ref}')
    body = review_body(root, result, previous, issue, decision, commit)
    pr = api(f'{API}/pulls', dict(base='develop', head=branch, title=title, body=body, draft=True))
    return '待维护者验收 ' + pr['html_url']


def reply(number, text):
    marker = '<!-- ddm-community-review -->'
    path = f'{API}/issues/{number}/comments'
    comments = api(path + '?per_page=100')
    body = marker + '\n' + text
    for comment in comments:
        if comment['user']['login'] == 'github-actions[bot]' and comment['body'].startswith(marker):
            if comment['body'] != body:
                subprocess.run(['gh', 'api', '--method', 'PATCH', f"{API}/issues/comments/{comment['id']}",
                                '--input', '-'], input=json.dumps(dict(body=body)).encode(), check=True,
                               stdout=subprocess.DEVNULL)
            return
    api(path, dict(body=body))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True, help='Clean checkout of official develop')
    parser.add_argument('--issue', type=int)
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    root = args.root.resolve()
    if not args.dry_run and git(root, 'remote', 'get-url', 'origin').removesuffix('.git') not in (
            f'https://github.com/{OFFICIAL}', f'git@github.com:{OFFICIAL}'):
        raise ValueError('仅可推送到官方插件仓库')
    if git(root, 'status', '--porcelain'):
        raise ValueError('请使用干净的 develop 源码副本')
    if args.issue is not None:
        if args.issue <= 0:
            parser.error('Issue 编号必须为正整数')
        issue = api(f'{API}/issues/{args.issue}')
        if 'pull_request' in issue or issue['state'] != 'open' or not issue['title'].startswith('[社区插件]'):
            raise ValueError('请指定开放的社区插件收录申请')
        try:
            repo, version = application(issue)
            result = candidate(repo, version)
            message = propose(root, result, issue=args.issue, dry_run=args.dry_run)
        except Exception as error:
            if not args.dry_run:
                message = str(error) if type(error) is ValueError else '请检查公开版本、清单和附件，或请维护者查看工作流日志'
                reply(args.issue, '暂未生成审核 PR。' + message + '。修正后请编辑本申请。')
            raise
        if not args.dry_run:
            reply(args.issue, message)
        print(message)
        return

    failures = []
    for path in sorted((root / 'community').glob('*.json')):
        try:
            entry = json.loads(path.read_bytes())
            if not entry['update_check']:
                continue
            if entry['id'] != path.stem:
                raise ValueError('登记文件与插件 ID 不一致')
            result = candidate(entry['repository'], previous=entry)
            if result:
                print(path.stem, propose(root, result, previous=entry, dry_run=args.dry_run))
            else:
                print(path.stem, '没有更新')
        except Exception as error:
            print(path.stem, type(error).__name__, error, file=sys.stderr)
            failures.append(path.stem)
    if failures:
        raise SystemExit('需检查的仓库：' + ', '.join(failures))


if __name__ == '__main__':
    main()
