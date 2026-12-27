"""Read public author releases as data. Never import or extract upstream code."""
import hashlib
import io
import json
from pathlib import PureWindowsPath
import re
import subprocess
import urllib.request
import zipfile

MAX_BYTES = 100 * 1024 * 1024
REQUIRED = {'plugin.py', 'plugin.json', 'README.md', 'CHANGELOG.md', 'LICENSE', 'NOTICE.md'}
VERSION = r'[0-9]+(?:\.[0-9]+){0,3}'
ID = r'[a-z][a-z0-9_]{0,63}'
REPOSITORY = r'[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}'
CONSENT = '我愿意在作者仓库接收反馈并维护插件，确认许可允许官方保存源码快照、构建和分发。'


class SubmissionError(ValueError):
    """An author can correct this input without maintainer intervention."""


def api(path, data=None, *, method=None):
    command = ['gh', 'api', path]
    if method:
        command.extend(['--method', method])
    if data is not None:
        command.extend(['--input', '-'])
    result = subprocess.run(command, input=json.dumps(data).encode() if data is not None else None,
                            stdout=subprocess.PIPE, check=True)
    return json.loads(result.stdout)


def version_key(version):
    if not re.fullmatch(VERSION, version):
        raise ValueError('版本必须由一至四段数字组成')
    parts = tuple(map(int, version.split('.')))
    return parts + (0,) * (4 - len(parts))


def application(issue):
    body = (issue.get('body') or '').replace('\r\n', '\n')
    fields = dict(re.findall(r'^### (.+)\n+([^\n]+)', body, re.MULTILINE))
    repo = fields.get('作者仓库', '').strip().removeprefix('https://github.com/').rstrip('/')
    version = fields.get('申请版本', '').strip().removeprefix('v')
    if not re.fullmatch(REPOSITORY, repo) or repo.split('/')[1] in ('.', '..'):
        raise ValueError('请填写完整的 GitHub 作者仓库地址')
    if repo.split('/')[0].lower() != issue['user']['login'].lower():
        raise ValueError('请由作者仓库所有者本人提交')
    if fields.get('维护与分发', '').lower() != '- [x] ' + CONSENT or not fields.get('功能及验收步骤'):
        raise ValueError('请补充验收步骤并勾选维护与分发确认')
    version_key(version)
    return repo, version


def source_files(tree):
    if tree['truncated']:
        raise ValueError('上游文件树不完整')
    files = {}
    seen = set()
    total = 0
    for item in tree['tree']:
        name = item['path']
        if name not in REQUIRED | {'icon.png'} and not name.startswith(('src/', 'assets/')):
            continue
        if item['type'] == 'tree':
            continue
        if item['type'] != 'blob' or item['mode'] not in ('100644', '100755'):
            raise ValueError('插件目录仅支持常规文件')
        for part in name.split('/'):
            if (not part or part.startswith('.') or part.endswith(('.', ' ')) or
                    re.search(r'[\\:*?"<>|\x00-\x1f]', part) or PureWindowsPath(part).is_reserved()
                    or part == '__pycache__' or part.endswith('.pyc')):
                raise ValueError('文件路径与宿主不兼容')
        if name.casefold() in seen:
            raise ValueError('文件名大小写冲突')
        seen.add(name.casefold())
        total += item['size']
        files[name] = item
    if REQUIRED - files.keys() or not 1 <= len(files) <= 256 or total > MAX_BYTES:
        raise ValueError('请核对模板必需文件、256 文件及 100 MiB 上限')
    return files


def verify_candidate(data, tree, owner, version, plugin_id):
    if not re.fullmatch(ID, plugin_id) or PureWindowsPath(plugin_id).is_reserved():
        raise ValueError('插件 ID 无效')
    expected = source_files(tree)
    contents = {}
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if len(archive.infolist()) != len(expected):
            raise ValueError('候选 ZIP 文件数量与源码不符')
        for item in archive.infolist():
            prefix = plugin_id + '/'
            name = item.filename.removeprefix(prefix)
            if (not item.filename.startswith(prefix) or name not in expected or name in contents
                    or item.file_size != expected[name]['size']
                    or (item.external_attr >> 16) & 0o170000 not in (0, 0o100000)):
                raise ValueError('ZIP 路径、类型或大小与源码不符')
            content = archive.read(item)
            oid = hashlib.sha1(f'blob {len(content)}\0'.encode() + content).hexdigest()
            if oid != expected[name]['sha']:
                raise ValueError('ZIP 与标签源码字节不一致')
            contents[name] = content
    manifest = json.loads(contents['plugin.json'])
    if (manifest['id'] != plugin_id or manifest['version'] != version
            or manifest['author'].lower() != owner.lower()):
        raise ValueError('插件 ID、版本或作者与申请不一致')
    version_key(manifest['min_app_version'])
    if (not re.fullmatch(r'[\w .+()（）·-]{1,80}', manifest['name'])
            or not manifest['name'].strip() or not manifest['description'].strip()):
        raise ValueError('名称或说明无效')
    for field in ('permissions', 'dependencies', 'host_capabilities'):
        if not isinstance(manifest[field], list) or not all(isinstance(v, str) and v.strip() for v in manifest[field]):
            raise ValueError('缺少合法的权限、依赖或宿主能力声明')
    if 'icon' in manifest and (manifest['icon'] != 'icon.png' or 'icon.png' not in contents):
        raise ValueError('请提供清单指定的 icon.png')
    for name in REQUIRED:
        if not contents[name].decode('utf-8').strip():
            raise ValueError('必需文件为空')
    return manifest, contents


def candidate(repo, version=None, previous=None):
    if not re.fullmatch(REPOSITORY, repo) or repo.split('/')[1] in ('.', '..'):
        raise ValueError('仓库名称无效')
    base = 'repos/' + repo
    metadata = api(base)
    if (metadata['full_name'].lower() != repo.lower() or metadata['private']
            or metadata['archived'] or not metadata['has_issues']):
        raise ValueError('请提供开放 Issues 的公开维护仓库')
    if previous and metadata['id'] != previous['repository_id']:
        raise ValueError('仓库身份发生变化，请人工核对')
    if version:
        version_key(version)
    endpoint = 'tags/v' + version if version else 'latest'
    release = api(f'{base}/releases/{endpoint}')
    tag = release['tag_name']
    if release['draft'] or release['prerelease'] or not tag.startswith('v') or (version and tag != 'v' + version):
        raise ValueError('请提供公开的 v数字版本稳定版')
    version = tag[1:]
    key = version_key(version)
    if previous and key <= version_key(previous['version']):
        return None
    assets = [a for a in release['assets'] if a['name'].endswith('.zip')]
    if len(assets) != 1 or not 0 < assets[0]['size'] <= MAX_BYTES:
        raise ValueError('Release 应包含一个不超过 100 MiB 的候选 ZIP')
    asset = assets[0]
    plugin_id = asset['name'].split('-')[0]
    if not re.fullmatch(ID, plugin_id) or asset['name'] != f'{plugin_id}-{version}.zip':
        raise ValueError('候选文件名应为 <id>-<版本>.zip')
    if previous and (previous['id'] != plugin_id or previous['repository'] != repo):
        raise ValueError('更新不得更换插件 ID 或来源')
    source = api(f'{base}/commits/refs/tags/{tag}')
    tree = api(f"{base}/git/trees/{source['commit']['tree']['sha']}?recursive=1")
    url = f"https://github.com/{repo}/releases/download/{tag}/{asset['name']}"
    with urllib.request.urlopen(url, timeout=45) as response:
        data = response.read(asset['size'] + 1)
    digest = hashlib.sha256(data).hexdigest()
    if len(data) != asset['size'] or asset['digest'] != 'sha256:' + digest:
        raise ValueError('候选 ZIP 大小或 SHA-256 与 GitHub 发布记录不符')
    manifest, contents = verify_candidate(data, tree, repo.split('/')[0], version, plugin_id)
    entry = dict(id=plugin_id, name=manifest['name'], author=manifest['author'],
                 repository=repo, repository_id=metadata['id'], issues=f'https://github.com/{repo}/issues',
                 version=version, commit=source['sha'], sha256=digest, size=len(data), update_check=True)
    return entry, manifest, contents
