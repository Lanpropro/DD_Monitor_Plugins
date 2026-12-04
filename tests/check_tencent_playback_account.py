"""Exercise only disposable browser profiles. No account credentials are required."""
import argparse
import asyncio
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
import unittest
from unittest.mock import AsyncMock, Mock, patch


parser = argparse.ArgumentParser()
parser.add_argument('--host', type=Path, required=True)
args, remaining = parser.parse_known_args()
sys.path[:0] = [str(args.host.resolve()), str(Path(__file__).resolve().parents[1] / 'plugins')]
from tencent_video_live import account_login, playback_account


class AccountTests(unittest.TestCase):
    def setUp(self):
        data = TemporaryDirectory()
        self.addCleanup(data.cleanup)
        self.root = Path(data.name) / 'profiles'
        self.revoke = Mock()
        self.account = playback_account.TencentPlaybackAccount(self.root, self.revoke)
        self.addCleanup(self.account.close)

    def login(self):
        with patch.object(playback_account, 'sign_in', return_value=True):
            self.account.begin_login()
        return self.account.snapshot()

    def test_switch_restore_expire_logout(self):
        anonymous, path = self.account.snapshot()
        self.assertIsNone(path)
        self.assertFalse(self.root.exists())
        account_id, profile = self.login()
        self.assertFalse(self.account.is_current(anonymous))
        self.assertEqual(self.account.status(), 'verified')
        reopened = playback_account.TencentPlaybackAccount(self.root, Mock())
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.status(), 'saved')
        self.assertEqual(reopened.snapshot()[1], profile)
        self.account.mark_verified(account_id, False)
        self.assertEqual(self.account.status(), 'expired')
        self.assertIsNone(self.account.snapshot()[1])
        self.account.mark_verified(account_id, True)
        self.assertEqual(self.account.status(), 'expired')
        self.account.logout()
        self.assertFalse(profile.exists())
        self.assertFalse((self.root/'active').exists())
        self.assertEqual(self.account.status(), 'guest')
        self.assertEqual(self.revoke.call_count, 2)

    def test_login_failure_preserves_previous_account(self):
        original = self.login()
        with patch.object(playback_account, 'sign_in', side_effect=RuntimeError('offline')):
            with self.assertRaises(RuntimeError):
                self.account.begin_login()
        self.assertEqual(self.account.snapshot(), original)
        self.assertEqual([p for p in self.root.iterdir() if p.is_dir()], [original[1]])

    def test_cancelled_concurrent_login_cannot_restore_after_logout(self):
        self.login()
        entered = Event()
        def signing_in(_profile, cancelled, on_identity):
            entered.set()
            self.assertTrue(cancelled.wait(5))
            return True
        with patch.object(playback_account, 'sign_in', side_effect=signing_in):
            worker = Thread(target=self.account.begin_login)
            worker.start()
            self.assertTrue(entered.wait(5))
            self.account.logout()
            worker.join(5)
            self.assertFalse(worker.is_alive())
        self.assertEqual(self.account.status(), 'guest')
        self.assertFalse(any(self.root.iterdir()))

    def test_unowned_profile_directory_is_preserved(self):
        other = self.root / ('a' * 32)
        other.mkdir(parents=True)
        (self.root/'active').write_text(other.name, encoding='ascii')
        reopened = playback_account.TencentPlaybackAccount(self.root, Mock())
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.status(), 'guest')
        reopened.logout()
        self.assertTrue(other.is_dir())

    def test_logout_retries_a_partially_removed_profile(self):
        _generation, old = self.login()
        (old / 'in-use').write_bytes(b'test')
        def temporarily_locked(path):
            self.assertEqual(path, old)
            (path / '.ddm-tencent-profile').unlink()
            raise PermissionError('browser file locked')
        with patch.object(playback_account.shutil, 'rmtree', side_effect=temporarily_locked):
            self.account.logout()
        self.assertEqual(self.account.status(), 'guest')
        self.assertTrue((old / 'in-use').is_file())
        self.assertTrue(old.with_suffix('.retired').is_file())
        self.account.logout()
        self.assertFalse(old.exists())
        self.assertFalse(old.with_suffix('.retired').exists())

    def test_startup_retries_only_retired_directories_and_preserves_active(self):
        _generation, old = self.login()
        with patch.object(playback_account.shutil, 'rmtree', side_effect=PermissionError('busy')):
            _, current = self.login()
        # A pending record may precede an interrupted active-pointer update.
        self.account._queue_removal(current)
        other = self.root / ('f' * 32)
        other.mkdir()
        other.with_suffix('.retired').write_text('invalid record', encoding='ascii')
        reopened = playback_account.TencentPlaybackAccount(self.root, Mock())
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.snapshot()[1], current)
        self.assertTrue(current.is_dir())
        self.assertTrue(other.is_dir())
        self.assertFalse(old.exists())
        self.assertFalse(old.with_suffix('.retired').exists())

    def test_cancelling_a_replacement_keeps_the_current_identity(self):
        first = self.login()
        def cancelled(_profile, _event, on_identity):
            self.account.cancel_login()
            return True
        with patch.object(playback_account, 'sign_in', side_effect=cancelled):
            self.account.begin_login()
        self.assertEqual(self.account.identity_generation, first[0])
        self.assertEqual(self.account.snapshot(), first)
        self.assertEqual(self.account.status(), 'verified')

    def test_only_unambiguous_official_ui_counts_as_an_identity(self):
        page = Mock()
        for state, expected in (({}, None), ({'guest':True}, False), ({'verified':True}, True),
                                ({'guest':True,'verified':True}, None)):
            page.command = AsyncMock(return_value={'result':{'value':state}})
            self.assertIs(asyncio.run(account_login.page_account_state(page)), expected)

    def test_display_follows_verified_generation(self):
        first = {'uid': '12345', 'uname': '测试账号'}
        def signed_in(_profile, _cancelled, display):
            display(first)
            return True
        with patch.object(playback_account, 'sign_in', side_effect=signed_in):
            self.account.begin_login()
        generation = self.account.identity_generation
        self.assertEqual(self.account.display_account(), first)
        second, _ = self.login()
        self.account.mark_verified(generation, True, first)
        self.assertEqual(self.account.display_account(), {})
        updates = Mock()
        self.account.displayChanged.connect(updates)
        self.account.mark_verified(second, True, first)
        self.account.mark_verified(second, True, {})
        self.assertEqual(self.account.display_account(), first)
        self.assertEqual(updates.call_count, 1)
        self.account.mark_verified(second, False)
        self.assertEqual(self.account.display_account(), {})
        self.assertEqual(updates.call_count, 2)

    def test_display_contains_only_a_valid_id_and_optional_nickname(self):
        page = Mock()
        for raw, expected in (({'uid': '12345', 'uname': '测\n试', 'extra': 'fixture'},
                               {'uid': '12345', 'uname': '测试'}),
                              ({'uid': '0', 'uname': 'guest'}, {}), (None, {})):
            page.command = AsyncMock(return_value={'result': {'value': raw}})
            self.assertEqual(asyncio.run(account_login.page_display_account(page)), expected)
        page.command = AsyncMock(side_effect=TimeoutError())
        self.assertEqual(asyncio.run(account_login.page_display_account(page)), {})

    def test_cancel_while_browser_is_closing_preserves_saved_identity(self):
        original = self.login()
        self.revoke.side_effect = self.account.cancel_login
        with patch.object(playback_account, 'sign_in', return_value=True):
            self.account.begin_login()
        self.assertEqual(self.account.snapshot(), original)
        self.assertEqual((self.root / 'active').read_text(), original[1].name)

    def test_hover_checks_the_official_account_menu_before_confirming(self):
        page = Mock()
        page.command = AsyncMock(side_effect=[
            {'result': {'value': {'x': 11, 'y': 22}}}, {},
            {'result': {'value': {'verified': True, 'guest': False}}},
        ])
        with patch.object(account_login.asyncio, 'sleep', new_callable=AsyncMock):
            self.assertTrue(asyncio.run(account_login.page_account_state(page)))
        self.assertEqual(page.command.await_args_list[1].args, (
            'Input.dispatchMouseEvent', {'type': 'mouseMoved', 'x': 11, 'y': 22}))

    def test_visible_sign_in_window_is_separate_from_verification(self):
        profile = self.root / 'new'
        process = Mock()
        process.poll.return_value = 0
        with (patch.object(account_login, '_find_browser', return_value='chrome'),
              patch.object(account_login.subprocess, 'Popen', return_value=process) as launch,
              patch.object(account_login, '_verify', new_callable=AsyncMock, return_value=True) as verify):
            self.assertTrue(account_login.sign_in(profile, Event()))
        invocation = launch.call_args.args[0]
        self.assertIn('--app=https://v.qq.com/', invocation)
        self.assertIn(f'--user-data-dir={profile}', invocation)
        self.assertFalse(any('remote-debugging' in arg for arg in invocation))
        self.assertEqual(verify.await_args.args[0], profile)


if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0], *remaining])
