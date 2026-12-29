"""Isolated metadata extraction. Optional in-memory input for one authorized room."""
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile
import time


class YouTubeMediaError(OSError):
    pass


class YouTubeVerificationRequired(YouTubeMediaError):
    @property
    def user_message(self):
        return str(self)


def stop_process(process):
    if process.poll() is None:
        if os.name == 'nt':
            subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5,
                creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def _requires_verification(text):
    return any(key in text for key in ('not a bot', 'sign in', 'login required', 'cookies are no longer valid',
                                       'http error 403', 'http error 429', 'account has been rate-limited'))


def failure_message(stderr, *, signed_in=False):
    text = stderr.lower()
    if signed_in and _requires_verification(text):
        return 'YouTube 账号需验证或已受限，已停止这一路的账号播放，请在官网确认'
    if 'not a bot' in text or 'sign in' in text:
        return 'YouTube 要求验证当前访问；高画质匿名取流暂不可用，请稍后重试'
    if 'timed out' in text or 'timeout' in text or 'ssl' in text or 'operation too slow' in text:
        return 'YouTube 高画质连接失败，请检查当前代理后重试'
    if 'po token' in text or 'potoken' in text or 'getpot' in text:
        return 'YouTube 高画质来源校验失败，请稍后重试'
    return 'YouTube 高画质解析失败，请刷新直播后重试'


def verify_account_runtime(root):
    # A previous anonymous run may have left a ready marker. Check the actual binaries.
    from .youtube_runtime import TOOLS
    for name, (_, expected) in TOOLS.items():
        with (root / name).open('rb') as source:
            if hashlib.file_digest(source, 'sha256').hexdigest() != expected:
                raise YouTubeMediaError('YouTube 账号播放组件校验失败，请重新安装组件')


def _account_input(access):
    cookies = access.cookies()
    if not cookies or any(not re.fullmatch(r'[A-Za-z0-9_-]+', key) or
                          not re.fullmatch(r'[^\s;\x00-\x1f\x7f]+', value) for key, value in cookies.items()):
        raise YouTubeVerificationRequired('YouTube 网页登录已失效，请重新网页登录')
    # Pinned yt-dlp scopes this compatibility header to the sole input host.
    # Never put the session in argv, the environment, a cookie file or media headers.
    header = 'Cookie:' + '; '.join(f'{key}={value}' for key, value in cookies.items())
    return ('--add-headers ' + shlex.quote(header) + '\n').encode('utf-8')


def extract_live(runtime, url, proxy, cancelled, *, access=None):
    root = Path(runtime)
    executable = root / 'yt-dlp.exe'
    node = root / 'node.exe'
    provider = root / 'provider'
    required = [executable, node]
    if access is None:
        required.append(provider / 'server/build/generate_once.js')
    if not all(path.is_file() for path in required):
        raise YouTubeMediaError('YouTube 高画质解析组件不完整，请更新 YouTube 插件')
    private_input = None
    if access is not None:
        if not re.fullmatch(r'https://www\.youtube\.com/(?:watch\?v=[\w-]{11}|channel/UC[\w-]{22}/live|@[\w.%~-]+/live)', url):
            raise YouTubeMediaError('YouTube 账号播放只支持官方直播链接')
        verify_account_runtime(root)
        if cancelled():
            raise YouTubeMediaError('YouTube 高画质解析已取消')
        private_input = _account_input(access)
        options = ['--config-locations', '-']
    else:
        options = ['--impersonate', 'chrome', '--plugin-dirs', str(provider / 'plugins'),
                   '--extractor-args', 'youtubepot-bgutilscript:server_home=' + str(provider / 'server'),
                   '--extractor-args', 'youtube:player_client=web;formats=incomplete']
    template = '{"id":%(id)j,"is_live":%(is_live)j,"live_status":%(live_status)j,' \
               '"formats":%(formats.:.{format_id,url,protocol,width,height,fps,tbr,vcodec,acodec,ext,target_duration})j}'
    command = [str(executable), '--ignore-config', '--no-cache-dir', '--no-playlist', '--no-progress',
        '--socket-timeout', '12', '--retries', '1', '--extractor-retries', '1',
        '--no-js-runtimes', '--js-runtimes', 'node:' + str(node), '--no-remote-components',
        '--no-plugin-dirs', *options,
        '--live-from-start', '--skip-download', '--proxy', proxy or '', '--print', template, '--', url]
    environment = {key: value for key, value in os.environ.items() if key.lower() not in
                   ('http_proxy', 'https_proxy', 'all_proxy', 'no_proxy', 'node_options')}
    if proxy:
        environment.update(HTTP_PROXY=proxy, HTTPS_PROXY=proxy, ALL_PROXY=proxy)
    environment.update(PYTHONIOENCODING='utf-8', PYTHONUTF8='1')
    with tempfile.TemporaryDirectory(prefix='ddm-youtube-') as cache:
        environment['XDG_CACHE_HOME'] = cache
        if cancelled():
            raise YouTubeMediaError('YouTube 高画质解析已取消')
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            stdin=subprocess.PIPE if private_input else subprocess.DEVNULL,
            env=environment, creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        deadline = time.monotonic() + 120
        try:
            while True:
                if cancelled():
                    raise YouTubeMediaError('YouTube 高画质解析已取消')
                if time.monotonic() >= deadline:
                    raise YouTubeMediaError('YouTube 高画质解析超时，请检查当前代理后重试')
                try:
                    output, errors = process.communicate(input=private_input, timeout=.2)
                    break
                except subprocess.TimeoutExpired:
                    private_input = None  # communicate retries must not submit input twice
                    continue
            if process.returncode:
                detail = errors.decode('utf-8', errors='replace')
                message = failure_message(detail, signed_in=access is not None)
                if access is not None and _requires_verification(detail.lower()):
                    raise YouTubeVerificationRequired(message)
                raise YouTubeMediaError(message)
            if len(output) > 16 * 1024 * 1024:
                raise YouTubeMediaError('YouTube 高画质响应过大')
            try:
                info = json.loads(output)
            except (ValueError, UnicodeError):
                raise YouTubeMediaError('YouTube 高画质响应无效') from None
            if not isinstance(info, dict) or info.get('is_live') is not True or info.get('live_status') != 'is_live':
                raise YouTubeMediaError('YouTube 此视频当前不是直播')
            return info
        finally:
            stop_process(process)
