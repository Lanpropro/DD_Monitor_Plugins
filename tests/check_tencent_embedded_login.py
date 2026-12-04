"""Verify account ownership, cancellation and repeated confirmations with disposable profiles."""
import argparse
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import AsyncMock, Mock, patch


parser = argparse.ArgumentParser()
parser.add_argument('--host', type=Path, required=True)
args, remaining = parser.parse_known_args()
sys.path[:0] = [str(args.host.resolve()), str(Path(__file__).resolve().parents[1] / 'plugins')]
from tencent_video_live import login_window, playback_account


class EmbeddedLoginTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.profiles = []
        self.account = playback_account.TencentPlaybackAccount(Path(temporary.name), Mock())
        self.addCleanup(self.account.close)
        def window(profile):
            self.profiles.append(profile)
            instance = Mock(hwnd=10 + len(self.profiles))
            instance.owns.side_effect = lambda hwnd: hwnd == instance.hwnd
            instance.find.return_value = instance.hwnd
            instance.process.poll.return_value = None
            instance.close.return_value = True
            return instance
        factory = patch.object(login_window, 'LoginWindow', side_effect=window)
        factory.start()
        self.addCleanup(factory.stop)
        self.confirmed = Event()

    def test_second_confirmation_reuses_candidate_and_rejects_stale_windows(self):
        seen, statuses = [], []
        def ready(hwnd):
            self.assertTrue(self.account.owns_login_window(hwnd))
            self.assertTrue(all(not self.account.owns_login_window(old) for old in seen))
            seen.append(hwnd)
            self.confirmed.set()
        with patch.object(login_window.account_login, '_verify', new_callable=AsyncMock,
                          side_effect=[False, None, True]):
            self.account.begin_embedded_login(ready, self.confirmed, statuses.append)
        self.assertEqual(statuses, ['verifying','guest','verifying','verify_unavailable','verifying'])
        self.assertEqual(len(seen), 3)
        self.assertEqual(len(set(self.profiles)), 1)
        self.assertEqual(self.account.snapshot()[1], self.profiles[0])
        self.assertTrue(all(not self.account.owns_login_window(old) for old in seen))

    def test_cancellation_preserves_existing_identity(self):
        with patch.object(playback_account, 'sign_in', return_value=True):
            self.account.begin_login()
        before = self.account.snapshot()
        def cancel(hwnd):
            self.assertTrue(self.account.owns_login_window(hwnd))
            self.account.cancel_login()
            self.assertFalse(self.account.owns_login_window(hwnd))
        with patch.object(login_window.account_login, '_verify') as verify:
            self.account.begin_embedded_login(cancel, self.confirmed)
        verify.assert_not_called()
        self.assertEqual(self.account.snapshot(), before)
        self.assertFalse(self.profiles[0].exists())

    def test_web_content_insets_are_read_only_for_the_active_browser(self):
        def inspect(hwnd):
            native = self.account._login_window
            native.document_insets.side_effect = lambda value: (6, 31, 6, 6) if value == hwnd else None
            self.assertEqual(self.account.login_window_insets(hwnd), (6, 31, 6, 6))
            self.assertIsNone(self.account.login_window_insets(hwnd + 1))
            self.account.cancel_login()
            self.assertIsNone(self.account.login_window_insets(hwnd))
        self.account.begin_embedded_login(inspect, self.confirmed)
        self.assertIsNone(self.account.login_window_insets(11))


if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0], *remaining])
