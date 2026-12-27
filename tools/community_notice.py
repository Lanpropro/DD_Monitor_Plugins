"""Route community intake to the repository maintainer without changing approval state."""
from functools import lru_cache
import subprocess
from urllib.parse import quote

from community_source import api

OFFICIAL = 'Lanpropro/DD_Monitor_Plugins'
API = 'repos/' + OFFICIAL
OWNER = OFFICIAL.split('/')[0]
MARKER = '<!-- ddm-community-review -->'
NOTICE = '<!-- ddm-community-notice-v1 -->'
COMMUNITY = '社区投稿'
REVIEW = '待人工验收'
AUTHOR = '待作者修正'
MAINTAINER = '待维护者处理'
COLORS = {COMMUNITY: '5319E7', REVIEW: 'FBCA04', AUTHOR: 'D4C5F9', MAINTAINER: 'D93F0B'}


@lru_cache(maxsize=1)
def ensure_labels():
    path = API + '/labels'
    existing = {label['name'] for label in api(path + '?per_page=100')}
    for name, color in COLORS.items():
        if name in existing:
            continue
        try:
            api(path, dict(name=name, color=color))
        except subprocess.CalledProcessError:
            # A second submission may have created the label concurrently.
            api(path + '/' + quote(name))


def route(number, state, *, assign):
    path = f'{API}/issues/{number}'
    item = api(path)
    if item['state'] != 'open':
        return
    wanted = {COMMUNITY, state}
    current = {label['name'] for label in item['labels']}
    if wanted - current:
        ensure_labels()
        api(path + '/labels', dict(labels=sorted(wanted - current)))
    for name in (current & COLORS.keys()) - wanted:
        api(path + '/labels/' + quote(name), method='DELETE')
    if assign and OWNER not in {user['login'] for user in item['assignees']}:
        assigned = api(path + '/assignees', dict(assignees=[OWNER]))
        if OWNER not in {user['login'] for user in assigned['assignees']}:
            raise RuntimeError('未能指派社区插件维护者')


def reply(number, text):
    path = f'{API}/issues/{number}/comments'
    body = MARKER + '\n' + text
    page = 1
    while True:
        comments = api(f'{path}?per_page=100&page={page}')
        for comment in comments:
            if comment['user']['login'] == 'github-actions[bot]' and comment['body'].startswith(MARKER):
                if comment['body'] != body:
                    api(f"{API}/issues/comments/{comment['id']}", dict(body=body), method='PATCH')
                return
        if len(comments) < 100:
            break
        page += 1
    api(path, dict(body=body))


def notify_review(pr, issue, *, replacement=False, manual=True):
    number = pr['number']
    if issue:
        # A replacement mentions the maintainer in the new PR so a comment edit is not the only signal.
        mention = '' if replacement else f'@{OWNER} '
        reply(issue, f'{mention}待维护者验收 {pr["html_url"]}')
        route(issue, REVIEW, assign=True)
    route(number, REVIEW if manual else MAINTAINER, assign=not issue or replacement)


def notify_failure(number, reason=None):
    if reason:
        reply(number, f'请作者修正后编辑原申请。{reason}')
        route(number, AUTHOR, assign=False)
    else:
        reply(number, f'@{OWNER} 请核对本次收录检查的日志及审核分支。作者暂时无需重复提交。')
        route(number, MAINTAINER, assign=True)
