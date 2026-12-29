"""youtube accounts: extracted platform responsibility."""
import hashlib
import json
import re
import time

import requests

from ddm import plugins as api
from ddm.global_danmaku import renderers
from ddm.live_danmaku import USER_AGENT
from .account_common import cookie_value, checked, progress


def _temporary_failure(error):
    if isinstance(error, requests.HTTPError):
        reply = error.response
        return (reply is not None and reply.status_code in (408, 500, 502, 503, 504)
                and 'Retry-After' not in reply.headers)
    if isinstance(error, (requests.exceptions.SSLError, requests.exceptions.ProxyError)):
        return False
    return isinstance(error, (requests.Timeout, requests.ConnectionError, requests.exceptions.ChunkedEncodingError))


def _read(session, cancelled, operation, *args, **params):
    # One host session spans account confirmation and all pages of one import.
    while not cancelled():
        try:
            return operation(session, *args, **params)
        except requests.RequestException as error:
            retries = getattr(session, '_ddm_youtube_retries', 0)
            if retries >= 2 or not _temporary_failure(error):
                raise
            if cancelled():
                return
            session._ddm_youtube_retries = retries + 1
            time.sleep(0.25 * (retries + 1))


def page_objects(page, pattern):
    # Scripts may also call these setters with expressions instead of JSON.
    decoder = json.JSONDecoder()
    for match in re.finditer(pattern + r'\s*(?=\{)', page):
        try:
            value, _ = decoder.raw_decode(page, match.end())
        except json.JSONDecodeError:
            continue
        yield value


def youtube_context(session):
    with session.get('https://www.youtube.com/feed/channels', timeout=(4, 8),
                     headers={'User-Agent': USER_AGENT}) as reply:
        reply.raise_for_status()
        page = reply.text
    config = {}
    for value in page_objects(page, r'\bytcfg\.set\s*\('):
        config.update(value)
    if 'LOGGED_IN' not in config:
        raise RuntimeError('无法解析 YouTube 登录配置，请重试或使用 OAuth 授权')
    if not config.get('LOGGED_IN'):
        raise api.LoginRequiredError('请先在 YouTube 官方页面完成登录')
    context = config.get('INNERTUBE_CONTEXT')
    if not isinstance(context, dict) or not isinstance(context.get('client'), dict):
        raise RuntimeError('YouTube 网页接口结构已变化，可使用 OAuth 授权读取')
    sid = cookie_value(session, 'SAPISID', 'youtube.com') or cookie_value(session, '__Secure-3PAPISID', 'youtube.com')
    if not sid:
        raise api.LoginRequiredError('YouTube 登录状态不完整，请重新打开网页登录')
    stamp = str(int(time.time()))
    signature = hashlib.sha1(f'{stamp} {sid} https://www.youtube.com'.encode()).hexdigest()
    headers = {'Authorization': f'SAPISIDHASH {stamp}_{signature}', 'Origin': 'https://www.youtube.com',
               'X-Origin': 'https://www.youtube.com', 'User-Agent': USER_AGENT,
               'X-Goog-AuthUser': str(config.get('SESSION_INDEX', 0))}
    if config.get('DELEGATED_SESSION_ID'):
        headers['X-Goog-PageId'] = str(config['DELEGATED_SESSION_ID'])
    return config, headers, page


def youtube_query(session, path, config, headers, **params):
    with session.post('https://www.youtube.com/youtubei/v1/' + path, timeout=(4, 8),
            headers=headers, json={'context': config['INNERTUBE_CONTEXT'], **params}) as reply:
        return checked(reply, 'YouTube')


def youtube_account(session, cancelled):
    vars(session).pop('_ddm_youtube_first_page', None)
    context = _read(session, cancelled, youtube_context)
    if context is None:
        return {}
    config, headers, _ = context
    data = _read(session, cancelled, youtube_query, 'account/account_menu', config, headers)
    if cancelled():
        return {}
    account = next(renderers(data, 'activeAccountHeaderRenderer'), None)
    if account is None:
        raise api.LoginRequiredError('未确认 YouTube 登录身份，请在官方页面完成登录')
    name = account.get('accountName', {}).get('simpleText') or ''.join(
        part.get('text', '') for part in account.get('accountName', {}).get('runs', []))
    identity = config.get('DELEGATED_SESSION_ID') or config.get('DATASYNC_ID')
    if not name or not isinstance(identity, str) or not identity:
        raise RuntimeError('YouTube 未返回稳定账号身份，可使用 OAuth 授权')
    photos = account.get('accountPhoto', {}).get('thumbnails', [])
    # An opaque local ID avoids exposing YouTube's internal session identifiers in the UI.
    uid = 'web-' + hashlib.sha256(identity.encode()).hexdigest()[:24]
    # Only the immediately following subscription read can consume this verified page.
    session._ddm_youtube_first_page = context
    return {'uid': uid, 'uname': name, 'face': photos[-1].get('url', '') if photos else ''}


def _subscription_rows(node, target=None):
    """Visit list containers only. Channel menus and page sidebars have independent commands."""
    if isinstance(node, list):
        for item in node:
            yield from _subscription_rows(item, target)
    elif isinstance(node, dict):
        target = _list_target(node) or target
        for key, value in node.items():
            if key in ('channelRenderer', 'continuationItemRenderer', 'messageRenderer'):
                if not isinstance(value, dict):
                    raise _PaginationError('结构异常')
                yield key, value, target
            elif key == 'continuations':
                if not isinstance(value, list):
                    raise _PaginationError('结构异常')
                for entry in value:
                    command = entry.get('nextContinuationData') if isinstance(entry, dict) else None
                    if not isinstance(command, dict):
                        raise _PaginationError('结构异常')
                    yield 'nextContinuationData', command, target
            elif key in ('twoColumnBrowseResultsRenderer', 'singleColumnBrowseResultsRenderer'):
                if not isinstance(value, dict) or not isinstance(value.get('tabs'), list):
                    continue
                tabs = [entry['tabRenderer'] for entry in value['tabs']
                        if isinstance(entry, dict) and isinstance(entry.get('tabRenderer'), dict)]
                active = [tab for tab in tabs if tab.get('selected') is True]
                if not active:
                    active = [tab for tab in tabs if 'selected' not in tab and 'content' in tab]
                if len(active) == 1:
                    yield from _subscription_rows(active[0].get('content'))
            elif key in ('contents', 'items', 'content', 'sectionListRenderer', 'itemSectionRenderer',
                         'shelfRenderer', 'expandedShelfContentsRenderer', 'verticalListRenderer',
                         'gridRenderer', 'richGridRenderer', 'richItemRenderer', 'continuationContents',
                         'sectionListContinuation', 'itemSectionContinuation', 'gridContinuation'):
                yield from _subscription_rows(value, target)


def _page_commands(endpoint):
    """Read executable commands, not menus or tracking data nested in the endpoint."""
    if not isinstance(endpoint, dict):
        return []
    if 'continuationCommand' in endpoint:
        command = endpoint['continuationCommand']
        return [command.get('token') if isinstance(command, dict) else None]
    executor = endpoint.get('commandExecutorCommand')
    if isinstance(executor, dict) and isinstance(executor.get('commands'), list):
        return [token for command in executor['commands'] for token in _page_commands(command)]
    return []


def _page_tokens(item):
    tokens = _page_commands(item.get('continuationEndpoint'))
    if tokens:
        return tokens
    button = item.get('button')
    if not isinstance(button, dict):
        return []
    renderer = button.get('buttonRenderer')
    if isinstance(renderer, dict):
        return [token for key in ('command', 'navigationEndpoint', 'serviceEndpoint')
                for token in _page_commands(renderer.get(key))]
    view = button.get('buttonViewModel')
    tap = view.get('onTap') if isinstance(view, dict) else None
    return _page_commands(tap.get('innertubeCommand')) if isinstance(tap, dict) else []


def _list_target(node):
    target = node.get('targetId')
    return target if isinstance(target, str) and target.strip() else None


def _subscription_page(data, continued, target):
    if not isinstance(data, dict):
        raise _PaginationError('结构异常')
    content = data.get('contents', data)
    if continued:
        batches = []
        for key in ('onResponseReceivedActions', 'onResponseReceivedEndpoints', 'onResponseReceivedCommands'):
            actions = data.get(key)
            if not isinstance(actions, list):
                continue
            for action in actions:
                if not isinstance(action, dict):
                    continue
                update = action.get('appendContinuationItemsAction') or action.get('reloadContinuationItemsCommand')
                if isinstance(update, dict) and 'continuationItems' in update:
                    batches.append((_list_target(update), update['continuationItems']))
        if batches:
            targets = {key for key, _ in batches}
            if targets != {None}:
                if target is None and len(targets) == 1:
                    target = next(iter(targets))
                if not target or target not in targets or None in targets:
                    raise _PaginationError('列表来源不明')
                batches = [(key, items) for key, items in batches if key == target]
            content = [items for _, items in batches]
            if not all(isinstance(items, list) for items in content):
                raise _PaginationError('结构异常')
            if not any(content):  # The server explicitly appended an empty final page.
                return [], target
    rows = list(_subscription_rows(content))
    if not rows:
        raise _PaginationError('未识别列表')

    # Only discard other sections' buttons if the channel list has its own marker.
    channels = {key for kind, _, key in rows if kind == 'channelRenderer' and key}
    markers = {key for kind, _, key in rows if kind in ('continuationItemRenderer', 'nextContinuationData') and key}
    if len(channels) > 1 or (target and channels and target not in channels):
        raise _PaginationError('列表来源不明')
    target = target or next(iter(channels), None)
    if markers:
        if not target and len(markers) == 1:
            target = next(iter(markers))
        if target not in markers:
            raise _PaginationError('列表来源不明')
        rows = [row for row in rows if row[2] in (None, target)]
    return rows, target


class _PaginationError(Exception):
    """Only fixed reason labels cross the UI boundary."""


def youtube_follows(session, cancelled):
    context = vars(session).pop('_ddm_youtube_first_page', None)
    if cancelled():
        return []
    if context is None:
        context = _read(session, cancelled, youtube_context)
        if context is None:
            return []
    config, headers, page = context
    pattern = r"""(?:\bytInitialData|window\[['"]ytInitialData['"]\])\s*="""
    rooms, cursors = {}, set()
    target = last_token = None

    def page_error(reason):
        return RuntimeError(f'YouTube 订阅分页没有前进（YT2-{reason}）第{len(cursors) + 1}页，已读{len(rooms)}个频道')

    data = next(page_objects(page, pattern), None)
    if data is None:
        raise page_error('未识别订阅页面')
    while not cancelled():
        try:
            rows, target = _subscription_page(data, bool(cursors), target)
        except _PaginationError as error:
            raise page_error(str(error)) from None
        tokens = []
        for kind, item, _ in rows:
            if cancelled():
                return []
            if kind == 'messageRenderer':
                continue
            if kind == 'nextContinuationData':
                tokens.append(item.get('continuation'))
                continue
            if kind == 'continuationItemRenderer':
                commands = _page_tokens(item)
                if not commands:
                    raise page_error('缺失翻页指令')
                tokens.extend(commands)
                continue
            channel = item
            cid = channel.get('channelId', '')
            if not isinstance(cid, str) or not re.fullmatch(r'UC[A-Za-z0-9_-]{22}', cid):
                raise page_error('频道编号无效')
            title = channel.get('title', {})
            name = title.get('simpleText') or ''.join(part.get('text', '') for part in title.get('runs', []))
            photos = channel.get('thumbnail', {}).get('thumbnails', [])
            rid = 'youtube:' + cid
            rooms[rid] = api.RoomInfo(room_id=rid, platform='youtube', uname=name or cid,
                face=photos[-1].get('url', '') if photos else '',
                extra={'live_known': False, 'playback_mode': 'stream'}).as_dict()
        progress(session, len(rooms))
        if cancelled():
            return []
        if not tokens:
            return list(rooms.values())
        if any(not isinstance(token, str) or not token.strip() for token in tokens):
            raise page_error('无效翻页标记')
        if len(set(tokens)) != 1:
            raise page_error('冲突标记')
        if tokens[0] in cursors:
            raise page_error('重复标记' if last_token == tokens[0] else '循环标记')
        last_token = tokens[0]
        cursors.add(last_token)
        data = _read(session, cancelled, youtube_query, 'browse', config, headers, continuation=last_token)
    return []
