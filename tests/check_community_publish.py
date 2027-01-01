"""Transport boundary tests. No calls to the live GitHub API."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from check_community import ROOT
import community_publish as publish
from community_risk import Decision, authorize


class GitHubTests(unittest.TestCase):
    @patch.object(publish, 'api', return_value={'permission': 'write'})
    def test_review_attached_to_head_and_latest_maintainer_decision(self, lookup):
        approved = dict(state='APPROVED', commit_id='pin', user={'login': 'alice'})
        self.assertTrue(publish.approved([approved], 'pin'))
        self.assertFalse(publish.approved([approved], 'new'))
        self.assertFalse(publish.approved([approved, dict(approved, state='DISMISSED')], 'pin'))
        with self.assertRaises(ValueError):
            publish.approved([dict(approved, state='CHANGES_REQUESTED'),
                              dict(approved, user={'login': 'bob'})], 'pin')
        lookup.return_value = {'permission': 'read'}
        self.assertFalse(publish.approved([approved], 'pin'))
        for risk, expected in [('yellow', True), ('orange', False)]:
            self.assertEqual(bool(authorize(Decision('L1', risk, (), ()), 'pin', 'review pin', 'write')), expected)

    @patch.object(publish, 'git')
    def test_queued_run_cannot_ignore_a_policy_change(self, git):
        git.side_effect = [None, 'old', 'new']
        with self.assertRaisesRegex(ValueError, '分级已变化'):
            publish.GitHub().check_policy()

    @patch.object(publish, 'git', return_value='base')
    @patch.object(publish, 'gh')
    @patch.object(publish, 'api')
    @patch.object(publish, 'check_runs')
    def test_merge_pins_head_and_does_not_bypass_protection(self, checks, api, gh, git):
        api.return_value = dict(head={'sha': 'pin'}, state='open', base={'ref': 'develop', 'sha': 'old-pr-base'},
                                draft=False, mergeable=True)
        remote = publish.GitHub()
        with self.assertRaises(ValueError):
            remote.merge(1, 'stale')
        gh.assert_not_called()
        gh.return_value = dict(merged=False)
        with self.assertRaises(ValueError):
            remote.merge(1, 'pin')
        self.assertEqual(gh.call_args.kwargs, dict(sha='pin', merge_method='merge'))
        checks.assert_called_once_with('pin')
        gh.reset_mock()
        git.side_effect = ['base', None, 'policy', 'policy', 'moved']
        with self.assertRaisesRegex(ValueError, '基线已变化'):
            remote.merge(1, 'pin')
        gh.assert_not_called()

    @patch.object(publish, 'gh')
    @patch.object(publish.time, 'sleep')
    def test_incomplete_or_failed_checks_stop_merges(self, sleep, gh):
        for status, conclusion in [('queued', None), ('completed', 'failure'), ('completed', 'cancelled')]:
            gh.return_value = [dict(check_runs=[dict(status=status, conclusion=conclusion)])]
            with self.assertRaises(ValueError):
                publish.check_runs('pin')
        gh.side_effect = [[dict(check_runs=[dict(status='queued', conclusion=None)])],
                          [dict(check_runs=[dict(status='completed', conclusion='success')])]]
        publish.check_runs('pin')
        sleep.assert_called_with(5)

    @patch.object(publish, 'gh')
    @patch.object(publish, 'api')
    def test_only_bot_pr_on_official_repo(self, api, gh):
        for user, repo in [('alice', publish.OFFICIAL), ('github-actions[bot]', 'alice/repo')]:
            api.return_value = dict(body=publish.MARKER, user={'login': user}, base={'ref': 'develop'}, head={'repo': {'full_name': repo}})
            with self.assertRaises(ValueError):
                publish.run(5, '', '', False)
        gh.assert_not_called()

    @patch.object(publish, 'gh')
    @patch.object(publish, 'api')
    @patch.object(publish, 'pages')
    @patch.object(publish.subprocess, 'check_output', return_value=b'zip')
    @patch.object(publish, 'verify')
    def test_draft_reverified_before_publishing(self, verify, download, pages, api, gh):
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder) / 'plugin-1.zip'
            asset = dict(id=123, name=archive.name)
            draft = dict(id=99, tag_name='plugin-v1', draft=True, prerelease=False, body='note', assets=[asset])
            pages.return_value = [draft]
            api.return_value = draft
            remote = publish.GitHub()
            def submit():
                return remote.publish(dict(id='plugin'), 'plugin-v1', archive, 'note')
            verify.side_effect = ValueError('changed')
            with self.assertRaises(ValueError):
                submit()
            gh.assert_not_called()
            verify.side_effect = None
            api.side_effect = [draft, dict(draft, assets=[dict(asset, id=456)])]
            with self.assertRaises(ValueError):
                submit()
            gh.assert_not_called()
            api.side_effect = None
            submit()
            self.assertEqual(archive.read_bytes(), b'zip')
            gh.assert_called_once_with('api', '-X', 'PATCH', publish.API + '/releases/99', draft=False)

    def test_release_is_opt_in_and_has_no_signing_secret(self):
        workflow = (ROOT / '.github/workflows/community-release.yml').read_text(encoding='utf8')
        signer = (ROOT / '.github/workflows/store-catalog.yml').read_text(encoding='utf8')
        public = signer.split('DDM_STORE_ED25519_PUBLIC: ')[1].splitlines()[0]
        self.assertIn('CATALOG_PUBLIC: ' + public, workflow)
        self.assertIn("github.ref == 'refs/heads/main'", workflow)
        self.assertIn("vars.DDM_COMMUNITY_RELEASE_ENABLED == 'true' &&", workflow)
        self.assertNotIn('secrets.', workflow)
        self.assertNotIn('pull_request_target', workflow)
        self.assertNotIn('github.event.pull_request.head', workflow)
        self.assertNotIn('github.event.comment.body }}', workflow)


if __name__ == '__main__':
    unittest.main()
