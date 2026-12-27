"""Prepare a reviewable tree without writing author files to the runner checkout."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from community_source import SubmissionError, ID

RESERVED = {'example_plugin', 'danmaku_log', 'bili_live', 'huya_watch', 'ddcut_replay'}


def json_bytes(data):
    return (json.dumps(data, ensure_ascii=False, indent=2) + '\n').encode()


def insert(text, anchor, line):
    if text.count(anchor) != 1:
        raise ValueError('文档索引已变化，请先核对 ' + anchor)
    return text.replace(anchor, anchor + '\n' + line, 1)


def snapshot(root, result, previous, base):
    entry, manifest, contents = result
    pid, version, name = entry['id'], entry['version'], entry['name']
    if not re.fullmatch(ID, pid) or pid in RESERVED:
        raise SubmissionError('插件 ID 已保留，请使用独立的新 ID')
    folder = root / 'plugins' / pid
    record = f'community/{pid}.json'
    if previous:
        if previous != json.loads((root / record).read_bytes()) or previous['id'] != pid:
            raise ValueError('插件登记已变化')
        old = json.loads((folder / 'plugin.json').read_bytes())
        if old['version'] != previous['version'] or old['name'] != name or old['author'] != entry['author']:
            raise ValueError('插件名称、作者或已登记的基线发生变化，请人工核对')
    else:
        taken = {p.name.casefold() for p in (root / 'plugins').iterdir()}
        if pid in taken or (root / record).exists() or (root / f'docs/changes/{pid}.md').exists():
            raise ValueError('插件 ID 已存在，请联系维护者申请迁移')
        for existing in (root / 'plugins').glob('*/plugin.json'):
            if json.loads(existing.read_bytes())['name'].casefold() == name.casefold():
                raise SubmissionError('插件名称已存在，请换用容易区分的名称')
        for saved in (root / 'community').glob('*.json'):
            if json.loads(saved.read_bytes())['repository_id'] == entry['repository_id']:
                raise SubmissionError('已有插件使用该作者仓库')

    changes = {f'plugins/{pid}/{path}': data for path, data in contents.items()}
    changes[record] = json_bytes(entry)
    url = 'https://github.com/' + entry['repository']
    issues = entry['issues']
    author = entry['author']
    tag = pid.replace('_', '-') + '-v' + version
    note = f'RELEASE-{tag}.md'
    notes = (f'# {name} v{version}\n\n'
             f'[作者项目]({url}) · [反馈问题]({issues}) · [更新记录]({url}/blob/{entry["commit"]}/CHANGELOG.md)\n\n'
             f'适用 DD监控室CE {manifest["min_app_version"]} 或更新版本。安装包为 `{pid}-{version}.zip`。\n')
    changes[f'docs/releases/{note}'] = notes.encode()
    sources = json.loads((root / 'docs/releases/sources.json').read_bytes())
    if any(item['tag'] == tag for item in sources['entries']):
        raise ValueError('官方版本号已有发布记录')
    sources['entries'].insert(0, dict(tag=tag, file=note, status='prepared', source_kind='repository_candidate',
                                      base_commit=base, last_edit_verified=False,
                                      sha256=hashlib.sha256(notes.encode()).hexdigest()))
    changes['docs/releases/sources.json'] = json_bytes(sources)

    def read(path):
        return (root / path).read_text(encoding='utf-8')

    changes['docs/releases/README.md'] = insert(
        read('docs/releases/README.md'), '## 待发布草稿', f'\n- [{name} {version}]({note}) · 社区插件待审核').encode()
    readme = read('README.md')
    center = read('docs/README.md')
    directory = read('community/README.md')
    if previous:
        old_version = previous['version']
        for current in (f'| `{pid}` | {old_version} |', f'| {old_version} | [README](../plugins/{pid}/README.md) |',
                        f'| {name} | {old_version} | [{author}]({url}) |'):
            if (readme + center + directory).count(current) != 1:
                raise ValueError('上个版本的索引需要人工核对')
        readme = readme.replace(f'| `{pid}` | {old_version} |', f'| `{pid}` | {version} |')
        link = f'[README](../plugins/{pid}/README.md)'
        center = center.replace(f'| {old_version} | {link}', f'| {version} | {link}')
        directory = directory.replace(f'| {name} | {old_version} | [{author}]({url}) |',
                                      f'| {name} | {version} | [{author}]({url}) |')
        pending = f'docs/releases/RELEASE-{pid.replace("_", "-")}-v{old_version}.md'
        readme = readme.replace(f'[待发布]({pending})', f'[待发布](docs/releases/{note})')
    else:
        icon = f'<img src="plugins/{pid}/icon.png" width="24" alt=""> ' if manifest.get('icon') else ''
        row = (f'| {icon}[{name}](plugins/{pid}/README.md) | [社区插件]({url}) · [反馈问题]({issues}) '
               f'| [@{author}](https://github.com/{author}) | [待发布](docs/releases/{note}) |')
        readme = insert(readme, '| 插件 | 功能 | 作者与维护 | 下载 |\n| --- | --- | --- | --- |', row)
        readme = insert(readme, '| 插件 | ID | 源码版本 |\n| --- | --- | --- |', f'| {name} | `{pid}` | {version} |')
        center = insert(center, '| 插件 | 源码版本 | 文档 |\n| --- | --- | --- |',
                        f'| {name} | {version} | [README](../plugins/{pid}/README.md) |')
        directory = insert(directory, '| 插件 | 源码版本 | 作者仓库 | 反馈 |\n| --- | --- | --- | --- |',
                           f'| {name} | {version} | [{author}]({url}) | [反馈问题]({issues}) |')
        changes['docs/changes/README.md'] = insert(
            read('docs/changes/README.md'), '| 插件 | 增量记录 | 上次公开发布基线 |\n| --- | --- | --- |',
            f'| {name} | [{pid}]({pid}.md) | 待首次发布 |').encode()
        changes[f'docs/changes/{pid}.md'] = (
            f'# {name}（`{pid}`）\n\n尚无公开发布。[首发草稿](../releases/{note}) · [反馈问题]({issues})\n\n## 待发布\n').encode()
        for form in ('1-bug', '2-feature', '3-question'):
            path = f'.github/ISSUE_TEMPLATE/{form}.yml'
            fallback = '        - 多个插件或暂不确定'
            changes[path] = read(path).replace(fallback, f'        - {name}\n{fallback}', 1).encode()
    changes['README.md'] = readme.encode()
    changes['docs/README.md'] = center.encode()
    changes['community/README.md'] = directory.encode()
    return changes


def git(root, *args, data=None, env=None):
    return subprocess.check_output(['git', *args], cwd=root, input=data, env=env).decode().strip()


def commit_snapshot(root, base, plugin_id, changes, title, *, shared=None):
    # A temporary index isolates multiple updates and removes files deleted upstream.
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(tmp) / 'index'),
                   GIT_AUTHOR_NAME='github-actions[bot]', GIT_COMMITTER_NAME='github-actions[bot]',
                   GIT_AUTHOR_EMAIL='41898282+github-actions[bot]@users.noreply.github.com',
                   GIT_COMMITTER_EMAIL='41898282+github-actions[bot]@users.noreply.github.com')
        git(root, 'read-tree', base, env=env)
        if plugin_id:
            git(root, 'rm', '--cached', '-qr', '--ignore-unmatch', '--', f'plugins/{plugin_id}', env=env)
        rows = []
        for path, data in changes.items():
            oid = git(root, 'hash-object', '-w', '--stdin', data=data)
            rows.append(f'100644 {oid}\t{path}\0')
        git(root, 'update-index', '-z', '--index-info', data=''.join(rows).encode(), env=env)
        tree = git(root, 'write-tree', env=env)
        extra = ['-p', shared] if shared else []
        return git(root, 'commit-tree', tree, '-p', base, *extra, '-m', title, env=env)


def source_commit(root, base, pid, changes):
    # Both PRs share only the plugin payload. Never promote unrelated develop history.
    payload = {k: v for k, v in changes.items()
               if k.startswith(f'plugins/{pid}/') or k == f'community/{pid}.json'}
    return commit_snapshot(root, base, pid, payload, f'Community source: {pid}')


def package_at(root, ref, pid):
    prefix = f'plugins/{pid}/'
    names = git(root, 'ls-tree', '-rz', '--name-only', ref, '--', prefix)
    return {name[len(prefix):]: subprocess.check_output(['git', 'show', f'{ref}:{name}'], cwd=root)
            for name in names.split('\0') if name}
