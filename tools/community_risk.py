"""Classify verified package bytes without importing author modules."""
import ast
from dataclasses import dataclass
import json
from pathlib import Path
import re

from community_source import version_key

POLICY = Path(__file__).with_name('community_policy.json')
SENSITIVE = {
    '网络': {'socket', 'requests', 'urllib', 'aiohttp', 'http', 'httpx', 'websockets', 'QtNetwork'},
    '凭据': {'credentials', 'cookies', 'cookie', 'keyring', 'getenv', 'environ', 'login'},
    '进程': {'subprocess', 'multiprocessing', 'Popen', 'system', 'QProcess', 'start_worker', 'ctypes'},
    '存储': {'open', 'unlink', 'rmtree', 'write_text', 'write_bytes', 'sqlite3', 'rename', 'remove'},
    '生命周期': {'on_load', 'on_unload', 'install', 'migrate', 'update_plugin'},
}
DYNAMIC = {'eval', 'exec', '__import__', 'compile', 'marshal', 'import_module'}
BINARY = {'.exe', '.dll', '.pyd', '.so', '.dylib', '.bat', '.cmd', '.ps1', '.sh', '.jar', '.wasm', '.pyc'}


@dataclass(frozen=True)
class Decision:
    level: str
    risk: str
    reasons: tuple
    paths: tuple

    @property
    def requires_regression(self):
        return self.level == 'L2' and self.risk == 'yellow'

    @property
    def automatic(self):
        return self.requires_regression or (self.risk == 'green' and self.level in ('L1', 'L2'))

    def summary(self):
        action = {'green': '自动发布', 'yellow': '维护者批准', 'orange': '人工验收并提供证据', 'red': '阻止发布'}
        if self.requires_regression:
            action['yellow'] = '最低版 CE 兼容和自动回归通过后自动合并发布'
        lines = [f'**{self.level} · {action[self.risk]}** · {len(self.paths)} 个文件变化',
                 '、'.join(self.reasons)]
        limit = 6 if self.requires_regression else 20
        for path in self.paths[:limit]:
            lines.append('- ' + re.sub(r'[^\w./+ -]', '·', path))
        if len(self.paths) > limit:
            lines.append(f'另有 {len(self.paths)-limit} 个文件，见完整差异。')
        return '\n'.join(lines)


def policy(pid, entry, path=POLICY):
    rule = json.loads(path.read_bytes()).get(pid, {})
    level = rule.get('level', 'L1')
    if level not in ('L1', 'L2') or rule.get('paused', False) is not False:
        raise ValueError('暂停社区发布或非社区维护等级')
    if rule and rule.get('repository_id') != entry['repository_id']:
        raise ValueError('信任登记与仓库身份不符')
    return level


def signals(raw):
    tree = ast.parse(raw)
    compile(tree, '<candidate>', 'exec')
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.alias):
            names.update(node.name.split('.'))
        elif isinstance(node, ast.ImportFrom):
            names.update((node.module or '').split('.'))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            names.add(node.name)
        elif isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute) and node.attr != 'exec':  # Qt dialogs use dialog.exec()
            names.add(node.attr)
    return names


def assess(result, previous, old, level='L1'):
    entry, manifest, files = result
    paths = tuple(sorted(k for k in old.keys() | files.keys() if old.get(k) != files.get(k)))
    blocked, manual = [], []
    if not previous:
        level = 'L0'
        manual.append('首次收录')
    else:
        if any(previous[k] != entry[k] for k in ('repository_id', 'repository', 'author', 'id', 'name')):
            blocked.append('来源或身份变化')
        if not previous['update_check'] or version_key(entry['version']) <= version_key(previous['version']):
            blocked.append('更新已暂停或版本未递增')
        before = json.loads(old['plugin.json'])
        if before['version'] != previous['version']:
            blocked.append('基线版本不符')
        for field in ('host_capabilities', 'permissions', 'dependencies', 'min_app_version'):
            if before.get(field) != manifest.get(field):
                manual.append(field + ' 变化')
        if level == 'L2':
            expected = dict(before, version=entry['version'], description=manifest['description'])
            if (len(json.loads(files['plugin.json'], object_pairs_hook=list)) != len(manifest)
                    or json.dumps(expected, sort_keys=True) != json.dumps(manifest, sort_keys=True)):
                manual.append('清单含重复字段或版本、描述以外的变化')
    for path in paths:
        data = files.get(path)
        if path in ('LICENSE', 'NOTICE.md', 'plugin.py'):
            manual.append('许可或入口变化')
        if data is None:
            if level == 'L2':
                manual.append('删除文件')
            continue
        suffix = Path(path).suffix.lower()
        if suffix in BINARY or data.startswith((b'MZ', b'\x7fELF')):
            blocked.append('新增或修改可执行文件')
        elif suffix == '.py':
            try:
                names = signals(data)
            except (SyntaxError, ValueError, TypeError, RecursionError):
                blocked.append('Python 编译失败')
                continue
            if names & DYNAMIC:
                blocked.append('存在动态代码执行，需专项处理')
            for label, words in SENSITIVE.items():
                if names & words:
                    manual.append(label + '相关代码')
        elif path not in ('plugin.json', 'README.md', 'CHANGELOG.md'):
            manual.append('非说明文件变化')
    if blocked:
        return Decision(level, 'red', tuple(dict.fromkeys(blocked)), paths)
    if len(paths) >= 10 or sum(len(files.get(p, b'')) for p in paths if p.endswith('.py')) > 100000:
        manual.append('大范围修改')
    if manual:
        return Decision(level, 'orange', tuple(dict.fromkeys(manual)), paths)
    # Only a single literal version replacement is exempt. Never normalize away
    # extra JSON keys, duplicate fields, type changes or other byte differences.
    pattern = rb'("version"\s*:\s*")' + re.escape(previous['version'].encode()) + b'"'
    replaced, count = re.subn(pattern, lambda m: m[1] + entry['version'].encode() + b'"', old['plugin.json'])
    if (set(paths) <= {'README.md', 'CHANGELOG.md', 'plugin.json'} and count == 1
            and replaced == files['plugin.json'] and dict(before, version=entry['version']) == manifest):
        return Decision(level, 'green', ('仅版本号或说明文档变化',), paths)
    return Decision(level, 'yellow', ('业务代码或清单变化',), paths)


def authorize(decision, sha, command, permission):
    if decision.risk == 'red':
        raise ValueError('阻止发布：' + '、'.join(decision.reasons))
    if not command:
        if decision.requires_regression:
            return '最低版 CE 兼容和自动回归核验'
        return '自动核验' if decision.automatic else None
    if permission not in ('admin', 'maintain', 'write'):
        raise ValueError('需要维护者权限')
    if command == 'review ' + sha:
        return '维护者批准' if decision.risk in ('yellow', 'green') else None
    if command == '/publish ' + sha and decision.risk in ('yellow', 'green'):
        return '维护者批准'
    if re.fullmatch(r'/accept ' + re.escape(sha) + r' \S[^\r\n]{3,300}', command):
        return '人工验收'
    raise ValueError('需匹配当前提交的批准或人工验收记录')
