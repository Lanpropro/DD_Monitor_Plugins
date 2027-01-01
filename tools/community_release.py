"""Rebuild trusted review snapshots from Git objects. Never execute an author checkout."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from store_catalog import package_details
from community_host import check_host
from community_risk import assess, authorize, policy
from community_snapshot import commit_snapshot, git, package_at, snapshot, source_commit
from community_source import ID, VERSION, REPOSITORY, candidate
from verify_plugin_release import verify


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def tag_for(entry):
    return entry['id'].replace('_', '-') + '-v' + entry['version']


def parents(root, sha):
    return git(root, 'show', '-s', '--format=%P', sha).split()


def ancestor(root, older, newer):
    git(root, 'merge-base', '--is-ancestor', older, newer)


@contextmanager
def view(root, ref):
    """Read only trusted base revisions. PR data stays in the object database."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'base'
        path.mkdir()
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(tmp) / 'index'))
        git(root, 'read-tree', ref, env=env)
        git(root, '-c', 'core.autocrlf=false', 'checkout-index', '-a',
            '--prefix=' + path.as_posix() + '/', env=env)
        yield path


def validate_tree(root, pin, expected):
    require(git(root, 'rev-parse', pin + '^{tree}') == git(root, 'rev-parse', expected + '^{tree}'),
            '审核范围与固定源码不符')


def prepare(root, branch, sha, command, permission, *, preview=False):
    match = re.fullmatch(rf'function/community/({ID})/v({VERSION})', branch)
    require(match and re.fullmatch('[0-9a-f]{40}', sha), '无效审核引用')
    pid, version = match.groups()
    record = f'community/{pid}.json'
    history = parents(root, sha)
    require(len(history) == 2, '候选缺少共享源码提交，请重新生成审核快照')
    base, shared = history
    ancestor(root, base, 'origin/develop')
    common, = parents(root, shared)
    ancestor(root, common, base)
    ancestor(root, common, 'origin/main')
    pinned = json.loads(git(root, 'show', f'{sha}:{record}'))
    require(pinned['id'] == pid and pinned['version'] == version
            and re.fullmatch(REPOSITORY, pinned['repository']), '登记与版本不符')
    level = policy(pid, pinned)
    with view(root, base) as tree:
        previous = json.loads((tree / record).read_bytes()) if (tree / record).exists() else None
        result = candidate(pinned['repository'], version, previous)
        require(result and result[0] == pinned, '候选身份、提交或附件在审核后发生变化')
        changes = snapshot(tree, result, previous, base)
    validate_tree(root, sha, commit_snapshot(root, base, pid, changes, 'check'))
    validate_tree(root, shared, source_commit(root, common, pid, changes))
    old = package_at(root, base, pid)
    if previous:
        previous_tag = 'refs/tags/' + tag_for(previous)
        for ref in ('origin/main', 'origin/develop'):
            ancestor(root, previous_tag, ref)
        require(package_at(root, previous_tag, pid) == old, '上次标签与审核基线不一致')
    decision = assess(result, previous, old, level)
    approval = authorize(decision, sha, command, permission)
    print(pid, version, decision.summary().splitlines()[0], approval or '等待确认')
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf8') as out:
            print(f'### {pid} {version} · {approval or "等待确认"}', decision.summary(), '', sep='\n', file=out)
    if not approval and not preview:
        return None
    # A rerun can resume after either PR merged, never overwrite a later version.
    plans = {}
    for target in ('develop', 'main'):
        ref = git(root, 'rev-parse', 'origin/' + target)
        with view(root, ref) as tree:
            current = json.loads((tree / record).read_bytes()) if (tree / record).exists() else None
            if current == pinned:
                ancestor(root, shared, ref)
                require(package_at(root, ref, pid) == result[2], '集成后文件被修改')
                continue
            require(current == previous and package_at(root, ref, pid) == old, '基线已变化或已暂停')
            if previous:
                entries = json.loads((tree / 'docs/releases/sources.json').read_bytes())['entries']
                require(any(x['tag'] == tag_for(previous) and x['status'] == 'online' for x in entries),
                        '上版发布收尾未完成')
            prepared = snapshot(tree, result, previous, ref)
            if target == 'develop':
                if ref != base:
                    merged = git(root, 'merge-tree', '--write-tree', ref, sha)
                    # Release notes record the original proposal base.
                    prepared['docs/releases/sources.json'] = prepared['docs/releases/sources.json'].replace(
                        f'"base_commit": "{ref}"'.encode(), f'"base_commit": "{base}"'.encode(), 1)
                    rebuilt = commit_snapshot(root, ref, pid, prepared, 'check')
                    validate_tree(root, merged, rebuilt)
                plans[target] = sha
            else:
                plans[target] = commit_snapshot(root, ref, pid, prepared, 'Release ' + tag_for(pinned),
                                                shared=shared)
    return result, shared, decision, approval, plans


def release(root, remote, pr, command='', permission='', *, dry_run=True, probe=False, preview=False):
    require(dry_run or not (probe or preview), '兼容性测试不能执行发布')
    sha = pr['head']['sha']
    plan = prepare(root, pr['head']['ref'], sha, command, permission, preview=preview)
    if not plan:
        return
    (entry, manifest, contents), shared, decision, approval, plans = plan
    pid, tag = entry['id'], tag_for(entry)
    existing = git(root, 'tag', '-l', tag)
    if existing:
        require(git(root, 'rev-parse', 'refs/tags/' + tag) == shared, '标签已存在且源码不同')
    else:
        git(root, 'tag', tag, shared)
    with tempfile.TemporaryDirectory() as folder:
        archive = Path(folder) / f"{pid}-{entry['version']}.zip"
        refs = tuple(plans.get(k, 'origin/' + k) for k in ('main', 'develop'))
        info = verify(root, pid, tag, archive, refs, build=True)
        package_details(archive.read_bytes(), pid, entry['version'])
        check_host(sha, entry, manifest['min_app_version'], archive, probe=probe,
                   regression=decision.requires_regression)
        if dry_run:
            print('仅预检', info)
            return
        if 'develop' in plans:
            remote.merge(pr['number'], sha)
        if 'main' in plans:
            remote.integrate('main', plans['main'], 'release/community/' + tag)
        remote.refresh()
        for ref in ('origin/develop', 'origin/main'):
            require(package_at(root, ref, pid) == contents, '合入文件与候选不符')
        verify(root, pid, tag, archive)
        remote.push_tag(tag)
        note = git(root, 'show', f'origin/main:docs/releases/RELEASE-{tag}.md')
        published = remote.publish(entry, tag, archive, note)
        # Always verify what a user can actually download before updating the store.
        archive.write_bytes(remote.download(published, archive.name))
        checked = verify(root, pid, tag, archive)
        remote.catalog(published, archive, checked)
        for target in ('main', 'develop'):
            ref = git(root, 'rev-parse', 'origin/' + target)
            with view(root, ref) as tree:
                changes = closeout(tree, entry, published, checked, pr, decision, approval)
            if changes:
                commit = commit_snapshot(root, ref, None, changes, 'Record ' + tag)
                remote.integrate(target, commit, f'function/community-log/{target}/{tag}')
        remote.refresh()
        for ref in ('origin/develop', 'origin/main'):
            recorded = json.loads(git(root, 'show', ref + ':docs/releases/sources.json'))['entries']
            require(any(row['tag'] == tag and row['status'] == 'online' and
                        row['assets'][0]['sha256'] == checked['sha256'] for row in recorded),
                    '发布记录未同步')
        return checked


def closeout(tree, entry, published, checked, pr, decision, approval):
    from community_snapshot import json_bytes
    pid, name, version = entry['id'], entry['name'], entry['version']
    tag, url = checked['tag'], published['html_url']
    link = f'[{tag}]({url})'
    prefix = 'docs/releases/'
    sources = json.loads((tree / (prefix + 'sources.json')).read_bytes())
    row, = [x for x in sources['entries'] if x['tag'] == tag]
    if row['status'] == 'online':
        require(row['release_id'] == published['id'] and row['assets'][0]['sha256'] == checked['sha256'],
                '已发布记录与下载不符')
        return {}
    asset, = published['assets']
    require(row['status'] == 'prepared' and
            (tree / (prefix + row['file'])).read_text('utf8').strip() == published['body'].strip(),
            '发布说明与已审核正文不同')
    row.update(status='online', source_kind='github_release', last_edit_verified=True,
               review_url=pr['html_url'], review_commit=pr['head']['sha'],
               author_commit=entry['commit'], author_sha256=entry['sha256'],
               release_id=published['id'], release_url=url, release_updated_at=published['updated_at'],
               release_published_at=published['published_at'], source_commit=checked['commit'],
               release_author=published['author']['login'], plugin_author=entry['author'],
               assets=[dict(name=asset['name'], url=asset['browser_download_url'],
                            sha256=checked['sha256'], size=checked['size'], id=asset['id'])])
    changes = {prefix + 'sources.json': json_bytes(sources)}
    # Keep versioned download receipts; never delete author or official assets here.
    changes[f'docs/releases/community/{tag}.json'] = json_bytes(row)

    def replace_line(file, needle, edit):
        text = (tree / file).read_text('utf8')
        line, = [s for s in text.splitlines() if needle in s]
        changes[file] = text.replace(line, edit(line), 1).encode()

    replace_line('README.md', f'](plugins/{pid}/README.md)',
                 lambda line: line.rsplit(' | ', 1)[0] + f' | [v{version}]({url}) |')
    replace_line('docs/changes/README.md', f']({pid}.md)',
                 lambda line: line.rsplit(' | ', 1)[0] + f' | {link} |')
    index = prefix + 'README.md'
    text = (tree / index).read_text('utf8')
    pending, = [s for s in text.splitlines() if f"]({row['file']})" in s]
    anchor = '## 当前在线发布说明\n\n| 插件 | 仓库说明 | GitHub 来源 |\n| --- | --- | --- |'
    require(anchor in text, '发布索引已变更')
    online = f"| {name} | [{version}]({row['file']}) | {link} |"
    changes[index] = text.replace(pending + '\n', '').replace(anchor, anchor + '\n' + online).encode()
    file = f'docs/changes/{pid}.md'
    history = (tree / file).read_text('utf8')
    history = re.sub(r'^尚无公开发布。.*$', f"反馈见 [作者仓库]({entry['issues']})。", history, flags=re.M)
    title = '## 待发布'
    require(history.count(title) == 1, '变更记录需要核对')
    if decision.requires_regression:
        approval += ' · 最低 CE 兼容及禁用、重新启用、卸载回归通过'
    evidence = (f"## 已发布 v{version}\n\n- {link} · [审核 #{pr['number']}]({pr['html_url']}) · "
                f"{decision.level} / {decision.risk} · {approval}。\n"
                f"- 作者提交 `{entry['commit']}`，官方安装包 SHA-256 `{checked['sha256']}`。")
    changes[file] = history.replace(title, title + '\n\n' + evidence, 1).encode()
    return changes
