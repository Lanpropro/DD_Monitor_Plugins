"""Open draft reviews for first submissions and newer stable author releases."""
import argparse
import json
import re
from pathlib import Path
import subprocess
import sys
import urllib.error
import zipfile

from community_host import stable_host, HOST
from community_source import ID, VERSION, SubmissionError, api, application, candidate, version_key
from community_snapshot import git, snapshot, commit_snapshot, source_commit, package_at
from community_risk import assess, policy
from community_notice import API, OFFICIAL, NOTICE, OWNER, notify_failure, notify_review, reply

MARKER = '<!-- ddm-community-release-v1 -->'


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
    elif decision.requires_regression:
        lines.append('启用自动发布后，最低版 CE 兼容检查和禁用、重新启用、卸载自动回归均通过，'
                     '才会自动合并并发布。维护者批准也不能跳过这些检查。')
    elif decision.risk == 'yellow':
        lines.append(f'维护者可在 GitHub 批准此提交，定时任务会继续发布。也可评论 `/publish {sha}` 批准此提交并发布。')
    elif decision.automatic:
        lines.append('发布自动化启用后再次核验并自动发布。')
    return '\n'.join(lines)


def open_reviews():
    page = 1
    while True:
        path = f'{API}/pulls?state=open&base=develop&per_page=100'
        batch = api(path if page == 1 else f'{path}&page={page}')
        yield from batch
        if len(batch) < 100:
            break
        page += 1


def first_review(pr):
    """Recognize both original intake PRs and the current bot format."""
    head = pr['head']
    if (pr['state'] != 'open' or pr['base']['ref'] != 'develop'
            or pr['user']['login'] != 'github-actions[bot]'
            or (head.get('repo') or {}).get('full_name') != OFFICIAL):
        return None
    match = re.fullmatch(rf'function/community/({ID})/v({VERSION})', head['ref'])
    if not match or not re.fullmatch('[0-9a-f]{40}', head['sha']):
        return None
    pid, version = match.groups()
    body = (pr.get('body') or '').replace('\r\n', '\n').removeprefix(MARKER + '\n')
    prefix = f'## 社区插件 {pid} v{version}\n\n收录申请及人工验收步骤见 #'
    link = re.match(re.escape(prefix) + r'([1-9][0-9]*)。', body)
    return (pid, version, int(link[1])) if link else None


def pending_update(root, pr, dry_run):
    match = first_review(pr)
    if not match:
        return
    pid, version, number = match
    if (root / 'community' / f'{pid}.json').exists():
        return
    issue = api(f'{API}/issues/{number}')
    if issue['state'] != 'open' or 'pull_request' in issue or not issue['title'].startswith('[社区插件]'):
        return
    repo, _ = application(issue)
    sha = pr['head']['sha']
    pinned = json.loads(git(root, 'show', f'{sha}:community/{pid}.json'))
    if (pinned['id'] != pid or pinned['version'] != version or pinned['repository'] != repo
            or not pinned['update_check'] or git(root, 'show', '-s', '--format=%an', sha) != 'github-actions[bot]'):
        raise ValueError('待收录申请与机器人快照不符')
    policy(pid, pinned)
    # Check identity and monotonic versions against the snapshot, but keep L0 for approval.
    result = candidate(repo, previous=pinned)
    if not result:
        return f'{pid} v{version} 待首次收录，暂无新版'
    if result[0]['id'] != pid or version_key(result[0]['version']) <= version_key(version):
        raise ValueError('待收录插件 ID 或版本不符')
    return propose(root, result, issue=number, dry_run=dry_run, replaces=pr)


def supersede(root, old, new, entry, issue):
    """Close only after GitHub confirms the linked replacement and both pinned heads."""
    current = api(f"{API}/pulls/{new['number']}")
    previous = api(f"{API}/pulls/{old['number']}")
    old_id = first_review(old)
    if (not old_id or (old_id[0], old_id[2]) != (entry['id'], issue)
            or version_key(old_id[1]) >= version_key(entry['version'])
            or first_review(previous) != old_id or previous['head']['sha'] != old['head']['sha']
            or first_review(current) != (entry['id'], entry['version'], issue)
            or not current['body'].startswith(MARKER)
            or f"接续审核 #{old['number']}。" not in current['body']
            or current['head']['sha'] != new['head']['sha']):
        raise ValueError('审核身份或关联已变化，保留旧 PR')
    sha = current['head']['sha']
    if json.loads(git(root, 'show', f"{sha}:community/{entry['id']}.json")) != entry:
        raise ValueError('新版审核快照不符，保留旧 PR')
    body = previous['body'] + f"\n\n已由新版审核 #{current['number']} 接续，旧版不合并。"
    notify_review(current, issue, replacement=True)
    api(f"{API}/pulls/{old['number']}", dict(body=body, state='closed'), method='PATCH')
    return f"已由 #{current['number']} 接续 #{old['number']}"


def propose(root, result, previous=None, issue=None, dry_run=False, *, replaces=None):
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
        if replaces and existing[0]['state'] == 'open':
            return supersede(root, replaces, existing[0], entry, issue)
        pr = existing[0]
        # Retry incomplete delivery only for drafts created with the new notification format.
        if (pr.get('state') == 'open' and NOTICE in (pr.get('body') or '')
                and pr['user']['login'] == 'github-actions[bot]'
                and (pr['head'].get('repo') or {}).get('full_name') == OFFICIAL
                and pr['head']['ref'] == branch
                and (not issue or first_review(pr) == (pid, version, issue))):
            notify_review(pr, issue, replacement='接续审核 #' in pr['body'], manual=decision.risk == 'orange')
        elif issue and pr.get('state') == 'open' and first_review(pr) != (pid, version, issue):
            reply(issue, '该版本已有审核记录 ' + pr['html_url'])
        return '该版本已有审核记录 ' + pr['html_url']
    for pr in open_reviews():
        if replaces and pr['number'] == replaces['number']:
            continue
        if pr['head']['ref'].startswith(prefix) and pr['head']['repo'] and pr['head']['repo']['full_name'] == OFFICIAL:
            message = '请先处理正在审核的候选 ' + pr['html_url']
            if issue:
                reply(issue, message)
            return message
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
    body += '\n\n' + NOTICE
    if previous or replaces:
        body += f'\n@{OWNER} 社区插件有新版，请核对上面的分级审核要求。'
    if replaces:
        body += f"\n\n接续审核 #{replaces['number']}。请按本次提交重新验收。"
    pr = api(f'{API}/pulls', dict(base='develop', head=branch, title=title, body=body, draft=True))
    if replaces:
        return supersede(root, replaces, pr, entry, issue)
    notify_review(pr, issue, manual=decision.risk == 'orange')
    return '待维护者验收 ' + pr['html_url']


def author_fix(error):
    """Only return public guidance for known submission errors, never raw API or runner output."""
    if isinstance(error, (zipfile.BadZipFile, UnicodeError, json.JSONDecodeError, KeyError, TypeError)):
        return '请检查候选 ZIP 和 plugin.json 的格式及必填字段。'
    if type(error) is ValueError:
        return str(error).replace('@', '＠')[:300]
    if isinstance(error, urllib.error.HTTPError) and error.code == 404:
        return '请检查候选 ZIP 的公开下载地址。'
    if isinstance(error, subprocess.CalledProcessError):
        try:
            response = json.loads(error.stdout or '{}')
        except ValueError:
            return None
        if isinstance(response, dict) and str(response.get('status')) == '404':
            return '请核对作者仓库地址、公开稳定版标签和附件是否可访问。'
    return None


def intake(root, number, issue, dry_run):
    try:
        repo, version = application(issue)
        result = candidate(repo, version)
    except Exception as error:
        if not dry_run:
            notify_failure(number, author_fix(error))
        raise
    try:
        message = propose(root, result, issue=number, dry_run=dry_run)
    except Exception as error:
        if not dry_run:
            reason = str(error) if isinstance(error, SubmissionError) else None
            if isinstance(error.__cause__, subprocess.CalledProcessError) and author_fix(error.__cause__):
                reason = '请核对清单声明的最低本体版本是否已正式发布。'
            notify_failure(number, reason)
        raise
    return message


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
        print(intake(root, args.issue, issue, args.dry_run))
        return

    failures = []
    for pr in list(open_reviews()):
        try:
            message = pending_update(root, pr, args.dry_run)
            if message:
                print(message)
        except Exception as error:
            print(pr['number'], type(error).__name__, error, file=sys.stderr)
            failures.append(f"#{pr['number']}")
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
