"""Offline community intake and release tests. No upstream code or accounts."""
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import call, patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import community_review as review
import community_notice as notice
import community_source as source
from community_snapshot import commit_snapshot, git, snapshot
from verify_plugin_release import verify


def fixture(version='1.0'):
    manifest = dict(id='sample_test', name='测试插件', author='alice', description='测试', version=version,
                    min_app_version='1.1.1', permissions=[], host_capabilities=[], dependencies=[])
    files = {name: name.encode() for name in source.REQUIRED}
    files['plugin.json'] = json.dumps(manifest).encode()
    files['plugin.py'] = b'raise RuntimeError("do not import")'
    if version == '1.0':
        files['src/obsolete.py'] = b'old'
    data = io.BytesIO()
    tree = []
    with zipfile.ZipFile(data, 'w') as package:
        for path, content in files.items():
            package.writestr('sample_test/' + path, content)
            sha = hashlib.sha1(f'blob {len(content)}\0'.encode() + content).hexdigest()
            tree.append(dict(path=path, mode='100644', type='blob', size=len(content), sha=sha))
    return data.getvalue(), dict(truncated=False, tree=tree)


def release(version='1.0', previous=None, **overrides):
    data, tree = fixture(version)
    repo = dict(full_name='alice/test', id=123, has_issues=True, private=False, archived=False)
    asset = dict(name=f'sample_test-{version}.zip', size=len(data), digest='sha256:' + hashlib.sha256(data).hexdigest())
    item = dict(tag_name='v' + version, draft=False, prerelease=False, assets=[asset])
    item.update(overrides)
    commit = dict(sha='a' * 40, commit=dict(tree=dict(sha='b' * 40)))
    with patch.object(source, 'api', side_effect=[repo, item, commit, tree]), \
            patch.object(source.urllib.request, 'urlopen', return_value=io.BytesIO(data)):
        return source.candidate('alice/test', None if previous else version, previous)


class ScheduleTests(unittest.TestCase):
    def test_beijing_noon_and_midnight(self):
        workflow = (ROOT / '.github/workflows/community-review.yml').read_text(encoding='utf-8')
        schedules = [line.strip() for line in workflow.splitlines() if line.strip().startswith('- cron:')]
        self.assertEqual(schedules, ["- cron: '0 4,16 * * *'"])


class SourceTests(unittest.TestCase):
    def test_application_requires_owner_and_consent(self):
        issue = {'user': {'login': 'Alice'}, 'body': '### 作者仓库\n\nhttps://github.com/alice/test\n\n'
                 '### 申请版本\n\nv1.0\n\n### 功能及验收步骤\n\n启动插件\n\n### 维护与分发\n\n- [x] ' + source.CONSENT}
        self.assertIn(source.CONSENT, (ROOT / '.github/ISSUE_TEMPLATE/4-community.yml').read_text(encoding='utf-8'))
        self.assertEqual(source.application(issue), ('alice/test', '1.0'))
        for bad in ('bob/test', 'alice/..', 'alice/test?ref=other', 'alice/test/pulls'):
            with self.assertRaises(ValueError):
                source.application(dict(issue, body=issue['body'].replace('alice/test', bad)))
        with self.assertRaises(ValueError):
            source.application(dict(issue, body=issue['body'].replace('[x]', '[ ]')))

    def test_version_and_origin(self):
        first = release()[0]
        self.assertEqual(first['issues'], 'https://github.com/alice/test/issues')
        for version in ('0.9', '1.0', '1.0.0'):
            self.assertIsNone(release(version, first))
        self.assertGreater(source.version_key('1.10'), source.version_key('1.9'))
        for changed in ({'repository_id': 998}, {'id': 'another'}):
            with self.assertRaises(ValueError):
                release('1.1', dict(first, **changed))
        for invalid in ({'draft': True}, {'prerelease': True}, {'tag_name': 'v2.0'}, {'assets': []}):
            with self.assertRaises(ValueError):
                release(**invalid)

    def test_source_and_zip_must_match(self):
        data, tree = fixture()
        for change in ({'sha': 'f' * 40}, {'mode': '120000'}, {'path': 'src/../unsafe.py'},
                       {'path': 'src/evil:stream'}, {'size': source.MAX_BYTES + 1}):
            bad = dict(tree, tree=[dict(tree['tree'][0], **change)] + tree['tree'][1:])
            with self.assertRaises(ValueError):
                source.verify_candidate(data, bad, 'alice', '1.0', 'sample_test')
        with self.assertRaises(ValueError):
            source.verify_candidate(data, tree, 'bob', '1.0', 'sample_test')
        with self.assertRaises(ValueError):
            source.verify_candidate(data, dict(tree, truncated=True), 'alice', '1.0', 'sample_test')
        extra = io.BytesIO(data)
        with zipfile.ZipFile(extra, 'a') as package:
            package.writestr('../extra.py', b'extra')
        with self.assertRaises(ValueError):
            source.verify_candidate(extra.getvalue(), tree, 'alice', '1.0', 'sample_test')


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(review, "stable_host", return_value="c"*40))
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for name in ('README.md', 'docs/README.md', 'docs/changes/README.md', 'docs/releases/README.md',
                     'docs/releases/sources.json', 'community/README.md', '.github/ISSUE_TEMPLATE/1-bug.yml',
                     '.github/ISSUE_TEMPLATE/2-feature.yml', '.github/ISSUE_TEMPLATE/3-question.yml'):
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / name, self.root / name)
        (self.root / 'plugins').mkdir()
        git(self.root, 'init', '-q')
        git(self.root, 'config', 'core.autocrlf', 'false')
        git(self.root, 'add', '--', 'README.md', 'docs', 'community', '.github')
        git(self.root, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'base')

    def test_collect_update_and_package(self):
        previous = None
        for version in ('1.0', '1.1'):
            result = release(version, previous)
            base = git(self.root, 'rev-parse', 'HEAD')
            changes = snapshot(self.root, result, previous, base)
            commit = commit_snapshot(self.root, base, 'sample_test', changes, 'candidate')
            self.assertEqual(git(self.root, 'status', '--porcelain'), '')
            git(self.root, 'checkout', '--detach', '-q', commit)
            previous = result[0]
            readme = (self.root / 'README.md').read_text(encoding='utf-8')
            self.assertIn(f'| `sample_test` | {version} |', readme)
            self.assertIn('https://github.com/alice/test/issues', readme)
            self.assertEqual(readme.count('](plugins/sample_test/README.md)'), 1)
            self.assertIn(f'v{version}.md', readme)
            self.assertIn('待发布', (self.root / 'docs/changes/sample_test.md').read_text(encoding='utf-8'))
            for form in (self.root / '.github/ISSUE_TEMPLATE').glob('*.yml'):
                self.assertEqual(form.read_text(encoding='utf-8').count('- 测试插件'), 1)
        self.assertFalse((self.root / 'plugins/sample_test/src/obsolete.py').exists())
        git(self.root, 'tag', 'sample-test-v1.1')
        archive = self.root / 'sample_test-1.1.zip'
        verify(self.root, 'sample_test', 'sample-test-v1.1', archive, ('HEAD',), build=True)
        with zipfile.ZipFile(archive) as package:
            self.assertEqual(package.read('sample_test/NOTICE.md'), b'NOTICE.md')
            self.assertEqual(package.read('sample_test/LICENSE'), b'LICENSE')

    def test_existing_or_reserved_plugin_is_protected(self):
        result = release()
        (self.root / 'plugins/SAMPLE_TEST').mkdir()
        with self.assertRaises(ValueError):
            snapshot(self.root, result, None, 'a' * 40)
        result[0]['id'] = 'bili_live'
        with self.assertRaises(ValueError):
            snapshot(self.root, result, None, 'a' * 40)

    def test_dry_run_existing_review_and_pending_version(self):
        result = release()
        with patch.object(review, 'api') as api, patch.object(review, 'commit_snapshot') as write, \
                patch.object(review, 'reply') as reply:
            with patch('builtins.print'):
                review.propose(self.root, result, issue=14, dry_run=True)
            api.assert_not_called()
            api.return_value = [dict(html_url='same')]
            self.assertIn('same', review.propose(self.root, result, issue=14))
            pending = dict(head=dict(ref='function/community/sample_test/v0.9', repo=dict(full_name=review.OFFICIAL)),
                           html_url='pending')
            api.side_effect = [[], [pending]]
            self.assertIn('pending', review.propose(self.root, result, issue=14))
            write.assert_not_called()
            reply.assert_called_once_with(14, '请先处理正在审核的候选 pending')

    @patch.object(review, 'notify_review')
    def test_push_only_the_review_branch_and_open_draft(self, notify):
        result = release()
        with tempfile.TemporaryDirectory() as remote:
            git(Path(remote), 'init', '--bare', '-q')
            git(self.root, 'remote', 'add', 'origin', remote)
            git(self.root, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
            with patch.object(review, 'api', side_effect=[[], [], {'html_url': 'review-url'}]) as api:
                self.assertIn('review-url', review.propose(self.root, result, issue=14))
                data = api.call_args.args[1]
                self.assertTrue(data['draft'])
                self.assertEqual(data['base'], 'develop')
                self.assertIn('#14', data['body'])
                self.assertIn(notice.NOTICE, data['body'])
                notify.assert_called_once_with(dict(html_url='review-url'), 14, manual=True)
                self.assertEqual(git(Path(remote), 'branch', '--format=%(refname:short)'), data['head'])
            with patch.object(review, 'api', side_effect=[[], [], {'html_url': 'retried'}]):
                self.assertIn('retried', review.propose(self.root, result, issue=14))



    def pending(self):
        base = git(self.root, 'rev-parse', 'HEAD')
        git(self.root, 'update-ref', 'refs/remotes/origin/main', base)
        result = release()
        sha = commit_snapshot(self.root, base, 'sample_test', snapshot(self.root, result, None, base), 'old')
        pr = dict(number=238, state='open', base=dict(ref='develop'), user=dict(login='github-actions[bot]'),
                  head=dict(ref='function/community/sample_test/v1.0', repo=dict(full_name=review.OFFICIAL), sha=sha),
                  body='## 社区插件 sample_test v1.0\n\n收录申请及人工验收步骤见 #237。')
        issue = dict(user=dict(login='alice'), state='open', title='[社区插件] Test',
                     body='### 作者仓库\n\nalice/test\n\n### 申请版本\n\nv1.0\n\n'
                          '### 功能及验收步骤\n\n启动插件\n\n### 维护与分发\n\n- [x] ' + source.CONSENT)
        return pr, issue, result[0]

    def test_pending_uses_original_consent_and_never_writes_on_preview(self):
        old, issue, pin = self.pending()
        new = release('1.1')
        with patch.object(review, 'api', return_value=issue) as api, patch.object(review, 'candidate') as fetch:
            for other in [dict(old, user=dict(login='human')), dict(old, state='closed'),
                          dict(old, body='manual'), dict(old, base=dict(ref='main'))]:
                self.assertIsNone(review.pending_update(self.root, other, False))
            api.assert_not_called()
            api.return_value = dict(issue, state='closed')
            self.assertIsNone(review.pending_update(self.root, old, False))
            api.return_value = dict(issue, user=dict(login='eve'))
            with self.assertRaises(ValueError):
                review.pending_update(self.root, old, False)
            fetch.assert_not_called()
            api.return_value = issue
            fetch.return_value = None
            self.assertIn('暂无新版', review.pending_update(self.root, old, False))
            fetch.assert_called_once_with('alice/test', previous=pin)
            fetch.return_value = new
            with patch('builtins.print') as output:
                review.pending_update(self.root, old, True)
                self.assertIn('L0', output.call_args.args[1])
            with patch.object(review, 'stable_host', side_effect=ValueError('unpublished')):
                with self.assertRaises(ValueError):
                    review.pending_update(self.root, old, True)
            (self.root / 'community/sample_test.json').write_text('{}')
            self.assertIsNone(review.pending_update(self.root, old, False))
            self.assertTrue(all(c.args == (review.API + '/issues/237',) for c in api.call_args_list))

    @patch.object(review, 'notify_review')
    def test_pending_creates_before_closing_and_recovers_after_interruption(self, notify):
        old, issue, pin = self.pending()
        new = release('1.1')
        writes = []
        with tempfile.TemporaryDirectory() as folder:
            remote = Path(folder)
            git(remote, 'init', '--bare', '-q')
            git(self.root, 'remote', 'add', 'origin', folder)
            def serve(path, data=None, method=None):
                if path.endswith('/issues/237'):
                    return issue
                if '?state=all' in path:
                    return []
                if '?state=open' in path:
                    return [old]
                if path.endswith('/pulls'):
                    self.assertTrue(data['draft'])
                    self.assertIn('接续审核 #238。', data['body'])
                    self.assertIn('/accept ', data['body'])
                    head = dict(old['head'], ref=data['head'], sha=git(remote, 'rev-parse', data['head']))
                    writes.append(dict(old, number=245, head=head, body=data['body']))
                    raise RuntimeError('network lost after creation')
                raise AssertionError(path)
            with patch.object(review, 'api', side_effect=serve), patch.object(review, 'candidate', return_value=new):
                with self.assertRaisesRegex(RuntimeError, 'network lost'):
                    review.pending_update(self.root, old, False)
            replacement, = writes
            self.assertEqual(review.first_review(replacement), ('sample_test', '1.1', 237))
            changed = dict(old, head=dict(old['head'], sha='d'*40))
            with patch.object(review, 'candidate', return_value=new), patch.object(review, 'api') as api:
                api.side_effect = [issue, [replacement], replacement, changed]
                with self.assertRaises(ValueError):
                    review.pending_update(self.root, old, False)
                self.assertEqual(api.call_count, 4)
                api.side_effect = [issue, [replacement], replacement, old, {}]
                self.assertIn('#245', review.pending_update(self.root, old, False))
                self.assertEqual(api.call_args.args[0], review.API + '/pulls/238')
                self.assertEqual(api.call_args.kwargs, dict(method='PATCH'))
                self.assertEqual(api.call_args.args[1]['state'], 'closed')
                self.assertIn('#245', api.call_args.args[1]['body'])
                self.assertIn('@Lanpropro', replacement['body'])
                notify.assert_called_once_with(replacement, 237, replacement=True)

    def test_registered_update_notifies_on_new_pr_without_original_issue(self):
        old, _, pin = self.pending()
        git(self.root, 'checkout', '--detach', '-q', old['head']['sha'])
        with tempfile.TemporaryDirectory() as folder:
            git(Path(folder), 'init', '--bare', '-q')
            git(self.root, 'remote', 'add', 'origin', folder)
            pr = dict(number=301, html_url='update-url')
            with patch.object(review, 'api', side_effect=[[], [], pr]) as api, \
                    patch.object(review, 'notify_review') as notify:
                review.propose(self.root, release('1.1', pin), previous=pin)
                body = api.call_args.args[1]['body']
                self.assertEqual(body.count('@Lanpropro'), 1)
                self.assertNotIn('收录申请及人工验收步骤见', body)
                notify.assert_called_once_with(pr, None, manual=False)

    def test_do_not_notify_old_or_closed_drafts(self):
        old, _, _ = self.pending()
        current = dict(old, html_url='new-url', body=old['body'] + '\n' + notice.NOTICE)
        with patch.object(review, 'api') as api, patch.object(review, 'notify_review') as notify:
            for pr in (dict(old, html_url='old-url'), dict(current, state='closed')):
                api.return_value = [pr]
                review.propose(self.root, release(), issue=237)
            notify.assert_not_called()
            api.return_value = [current]
            review.propose(self.root, release(), issue=237)
            notify.assert_called_once_with(current, 237, replacement=False, manual=True)


class NotificationTests(unittest.TestCase):
    def test_initial_notice_and_next_upstream_release(self):
        with patch.object(notice, 'route') as route, patch.object(notice, 'reply') as reply:
            notice.notify_review(dict(number=296, html_url='new-url'), 291)
            reply.assert_called_once_with(291, '@Lanpropro 待维护者验收 new-url')
            self.assertEqual(route.call_args_list, [call(291, notice.REVIEW, assign=True),
                                                    call(296, notice.REVIEW, assign=False)])
            reply.reset_mock()
            notice.notify_review(dict(number=301), None)
            reply.assert_not_called()
            route.assert_called_with(301, notice.REVIEW, assign=True)
            notice.notify_review(dict(number=303), None, manual=False)
            route.assert_called_with(303, notice.MAINTAINER, assign=True)
            notice.notify_review(dict(number=302, html_url='next-url'), 291, replacement=True)
            reply.assert_called_once_with(291, '待维护者验收 next-url')
            route.assert_called_with(302, notice.REVIEW, assign=True)

    def test_preserve_other_labels_assignees_and_retry_without_writes(self):
        item = dict(state='open', labels=[dict(name='其他'), dict(name=notice.AUTHOR)],
                    assignees=[dict(login='another')])
        with patch.object(notice, 'ensure_labels'), patch.object(notice, 'api') as api:
            api.side_effect = [item, [], [], dict(assignees=[dict(login=notice.OWNER)])]
            notice.route(291, notice.REVIEW, assign=True)
            path = notice.API + '/issues/291'
            self.assertEqual(api.call_args_list, [
                call(path), call(path + '/labels', dict(labels=sorted([notice.COMMUNITY, notice.REVIEW]))),
                call(path + '/labels/' + notice.quote(notice.AUTHOR), method='DELETE'),
                call(path + '/assignees', dict(assignees=['Lanpropro']))])
            api.reset_mock()
            api.side_effect = [dict(state='open', labels=[dict(name=label) for label in
                                   (notice.COMMUNITY, notice.REVIEW, '其他')], assignees=[dict(login=notice.OWNER)])]
            notice.route(291, notice.REVIEW, assign=True)
            api.assert_called_once_with(path)

    def test_reuse_only_bot_comment_and_skip_identical_body(self):
        c = dict(id=11, user=dict(login='github-actions[bot]'), body=notice.MARKER + '\nold')
        fake = dict(c, user=dict(login='alice'))
        with patch.object(notice, 'api') as api:
            api.side_effect = [[fake, c], {}, [c]]
            notice.reply(291, 'new')
            self.assertEqual(api.call_args_list[1], call(notice.API + '/issues/comments/11',
                             dict(body=notice.MARKER + '\nnew'), method='PATCH'))
            notice.reply(291, 'old')
            self.assertEqual(api.call_count, 3)

    def test_validation_and_maintainer_errors_and_preview(self):
        with patch.object(review, 'application', return_value=('alice/test', '1.0')), \
                patch.object(review, 'candidate') as fetch, patch.object(notice, 'reply') as reply, \
                patch.object(notice, 'route') as route:
            fetch.side_effect = ValueError('ZIP 与标签源码字节不一致')
            with self.assertRaises(ValueError):
                review.intake(None, 291, {}, True)
            reply.assert_not_called()
            route.assert_not_called()
            with self.assertRaises(ValueError):
                review.intake(None, 291, {}, False)
            self.assertNotIn('@', reply.call_args.args[1])
            self.assertIn('ZIP', reply.call_args.args[1])
            route.assert_called_once_with(291, notice.AUTHOR, assign=False)
            fetch.side_effect = RuntimeError('private details')
            with self.assertRaises(RuntimeError):
                review.intake(None, 291, {}, False)
            self.assertNotIn('private details', reply.call_args.args[1])
            self.assertIn('@Lanpropro', reply.call_args.args[1])
            route.assert_called_with(291, notice.MAINTAINER, assign=True)
            fetch.side_effect = None
            with patch.object(review, 'propose', side_effect=ValueError('同名审核分支冲突')):
                with self.assertRaises(ValueError):
                    review.intake(None, 291, {}, False)
                route.assert_called_with(291, notice.MAINTAINER, assign=True)

    def test_missing_release_and_label_creation_race(self):
        error = subprocess.CalledProcessError(1, 'gh', output=b'{"status": "404"}')
        self.assertIn('公开稳定版', review.author_fix(error))
        notice.ensure_labels.cache_clear()
        self.addCleanup(notice.ensure_labels.cache_clear)
        with patch.object(notice, 'api') as api:
            api.side_effect = [[dict(name=n) for n in notice.COLORS if n != notice.AUTHOR], error, {}]
            notice.ensure_labels()
            api.assert_called_with(notice.API + '/labels/' + notice.quote(notice.AUTHOR))


if __name__ == '__main__':
    unittest.main()
