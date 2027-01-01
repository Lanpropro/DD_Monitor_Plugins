"""Resolve official CE releases and bind offline load checks to reviewed snapshots."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from community_source import api, version_key

HOST = 'Lanpropro/DD_Monitor_CE'
TOOLS = Path(__file__).resolve().parent


def stable_host(minimum):
    version_key(minimum)
    tag = 'v' + minimum
    base = 'repos/' + HOST
    try:
        item = api(f'{base}/releases/tags/{tag}')
    except subprocess.CalledProcessError as exc:
        raise ValueError(f'无法确认最低 CE {tag} 已正式发布，请检查版本或稍后重试') from exc
    if (item['tag_name'] != tag or item['draft'] or item['prerelease'] or not item['published_at']):
        raise ValueError(f'最低 CE {tag} 必须已有正式发布')
    obj = api(f'{base}/git/ref/tags/{tag}')['object']
    if obj['type'] == 'tag':
        obj = api(f"{base}/git/tags/{obj['sha']}")['object']
    if obj['type'] != 'commit' or not re.fullmatch('[a-f0-9]{40}', obj['sha']):
        raise ValueError('最低本体标签未指向提交')
    return obj['sha']


def sandbox(archive, minimum, commit, *, regression=False):
    # Build dependencies from CE only. No author files or git metadata in the image.
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder)
        host = path / 'ce'
        subprocess.run(['git', 'init', '-q', host], check=True)
        subprocess.run(['git', 'fetch', '--depth=1', '--no-tags', f'https://github.com/{HOST}.git',
                        'refs/tags/v' + minimum], cwd=host, check=True, timeout=180)
        if subprocess.check_output(['git', 'rev-parse', 'FETCH_HEAD^{commit}'], cwd=host).decode().strip() != commit:
            raise ValueError('最低本体标签已移动')
        subprocess.run(['git', 'checkout', commit, '--', 'requirements.txt', 'ddm', 'blivedm'], cwd=host, check=True)
        shutil.rmtree(host / '.git')
        build = path / 'build'
        build.mkdir()
        shutil.copy(host / 'requirements.txt', build)
        image = 'ddm-ce-' + commit
        subprocess.run(['docker', 'build', '-t', image, '-f', TOOLS / 'community_host.Dockerfile', build],
                       check=True, timeout=600)
        shutil.copy(TOOLS / 'community_probe.py', path / 'probe.py')
        shutil.copy(archive, path / 'plugin.zip')
        path.chmod(0o755)
        result = subprocess.run([
            'docker', 'run', '--rm', '--network=none', '--read-only', '--cap-drop=ALL',
            '--security-opt=no-new-privileges', '--user=65534:65534', '--pids-limit=96',
            '--memory=1g', '--cpus=2', '--tmpfs=/tmp:rw,size=256m,mode=1777',
            '--mount', f'type=bind,src={path},dst=/input,readonly', image, minimum,
            *(['--l2'] if regression else []),
        ], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
        # Do not forward untrusted stdout as workflow commands.
        expected = b'L2 lifecycle OK' if regression else b'CE load OK'
        if result.returncode or not result.stdout.rstrip().endswith(expected):
            message = result.stdout[-1000:].decode('utf8', 'replace')
            raise ValueError(f'最低 CE v{minimum} 插件检查失败 {message!r}')
        print(f'最低 CE v{minimum} 安装与加载通过', flush=True)
        if regression:
            print('L2 禁用、重新启用和卸载回归通过', flush=True)


def check_host(sha, entry, minimum, archive, *, probe, regression=False):
    commit = stable_host(minimum)
    # Both jobs rebuild and verify every file from the same git tree. ZIP timestamps may differ.
    identity = [sha, entry['sha256'], minimum, commit,
                os.environ.get('GITHUB_RUN_ID'), os.environ.get('GITHUB_RUN_ATTEMPT')]
    key = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    print(f"CE v{minimum} {commit} · {entry['id']} {entry['version']} · {sha}", flush=True)
    if probe:
        sandbox(archive, minimum, commit, regression=regression)
        with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf8') as out:
            print(f'ce_{key}=passed', file=out)
            if regression:
                print(f'l2_{key}=passed', file=out)
        return
    checks = json.loads(os.environ.get('CE_CHECKS') or '{}')
    if checks.get('ce_' + key) != 'passed':
        raise ValueError(f'缺少当前提交对应的 CE v{minimum} 安装加载通过记录，停止发布')
    if regression and checks.get('l2_' + key) != 'passed':
        raise ValueError('缺少当前提交对应的 L2 生命周期回归通过记录，停止发布')
