"""Playback history POST contract. Only synthetic cookies and loopback HTTP."""
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Event, Thread, current_thread
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

from check_bili_watchlater import http_api
from ddm_plugin_bili_watchlater import history_report as history


COOKIES = {'SESSDATA': 'fixture', 'bili_jct': 'fixture-csrf'}


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.reporter = history.HistoryReporter()
        self.trace = self.enterContext(patch.object(history, 'trace_event'))
        self.addCleanup(self.finish)

    def finish(self):
        self.reporter.close()
        self.wait_idle()

    def wait_idle(self):
        worker = self.reporter._worker
        if worker:
            worker.join(3)
            self.assertFalse(worker.is_alive())

    def test_loopback_report_part_progress_and_completion(self):
        received = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers['Content-Length'])).decode()
                received.append((self.path, self.headers['Cookie'], parse_qs(body)))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"code":0}')

            def log_message(self, *args):
                pass

        server = self.enterContext(HTTPServer(('127.0.0.1', 0), Handler))
        thread = Thread(target=server.serve_forever, args=(.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        path = '/x/v2/history/report'
        self.assertEqual(history.REPORT_ENDPOINT, 'https://api.bilibili.com' + path)
        endpoint = f'http://127.0.0.1:{server.server_port}' + path
        # Do not inherit system proxies even in an account-free test.
        session = http_api.requests.Session

        def direct():
            client = session()
            client.trust_env = False
            return client

        with patch.object(history, 'REPORT_ENDPOINT', endpoint), patch.object(http_api.requests, 'Session', direct):
            self.assertTrue(self.reporter.submit(dict(COOKIES, unrelated='secret'), 101, 202, 32.9))
            self.wait_idle()
            self.assertTrue(self.reporter.submit(COOKIES, 101, 202, 0, ended=True))
            self.wait_idle()
        self.assertEqual(len(received), 2)
        for (target, cookies, form), seconds in zip(received, ('32', '-1')):
            self.assertEqual(target, path)
            self.assertEqual(set(cookies.split('; ')), {'SESSDATA=fixture', 'bili_jct=fixture-csrf'})
            self.assertEqual(form, dict(aid=['101'], cid=['202'], progress=[seconds], csrf=['fixture-csrf']))
        self.trace.assert_not_called()

    def mock_http(self):
        session = self.enterContext(patch.object(http_api.requests, 'Session')).return_value
        session.post.return_value = Mock(status_code=200, json=lambda: {'code': 0})
        return session.post

    def test_no_empty_progress_anonymous_or_missing_ids(self):
        post = self.mock_http()
        for cookies in (None, {}, {'SESSDATA': 'fixture'}, {'bili_jct': 'csrf'}):
            self.assertFalse(self.reporter.submit(cookies, 11, 23, 50))
        for args in ((0, 23, 50), (11, 0, 50), (11, 23, .4), (11, 23, -1), (11, 23, float('nan'))):
            self.assertFalse(self.reporter.submit(COOKIES, *args, force=True))
        self.wait_idle()
        post.assert_not_called()

    def test_limit_regular_reports_but_keep_pause_and_backward_seek(self):
        post = self.mock_http()
        submit = self.reporter.submit
        with patch.object(history, 'monotonic', return_value=100.) as clock:
            self.assertTrue(submit(COOKIES, 11, 21, 50.4))
            self.wait_idle()
            self.assertFalse(submit(COOKIES, 11, 21, 50.8, force=True))
            clock.return_value += 14
            self.assertFalse(submit(COOKIES, 11, 21, 64))
            clock.return_value += 1
            self.assertTrue(submit(COOKIES, 11, 21, 65))
            self.wait_idle()
            self.assertTrue(submit(COOKIES, 11, 21, 30, force=True))
            self.wait_idle()
        self.assertEqual([call.kwargs['data']['progress'] for call in post.call_args_list], ['50', '65', '30'])
        self.assertFalse(post.call_args.kwargs['allow_redirects'])
        self.assertTrue(post.call_args.kwargs['timeout'])

    def hold_first_post(self, code=0):
        post = self.mock_http()
        entered, release = Event(), Event()
        self.addCleanup(release.set)
        threads = []

        def deliver(*args, **kwargs):
            threads.append(current_thread())
            if len(threads) == 1:
                entered.set()
                release.wait(2)
                return Mock(status_code=200, json=lambda: {'code': code})
            return post.return_value

        post.side_effect = deliver
        self.assertTrue(self.reporter.submit(COOKIES, 11, 21, 12))
        self.assertTrue(entered.wait(1))
        self.assertIsNot(threads[0], current_thread())
        return post, release

    def test_serializes_parts_coalesces_pending_seconds_and_drains_on_close(self):
        post, release = self.hold_first_post()
        submit = self.reporter.submit
        self.assertTrue(submit(COOKIES, 11, 21, 21, force=True))
        self.assertTrue(submit(COOKIES, 11, 21, 24, force=True))
        self.assertTrue(submit(COOKIES, 11, 22, 2))
        self.reporter.close()
        self.assertFalse(submit(COOKIES, 11, 22, 5, force=True))
        self.assertEqual(post.call_count, 1)
        release.set()
        self.wait_idle()
        sent = [call.kwargs['data'] for call in post.call_args_list]
        self.assertEqual([(form['cid'], form['progress']) for form in sent],
                         [('21', '12'), ('21', '24'), ('22', '2')])

    def test_account_reset_drops_pending_and_ignores_late_auth_error(self):
        post, release = self.hold_first_post(-101)
        self.assertTrue(self.reporter.submit(COOKIES, 11, 21, 88, force=True))
        self.reporter.reset()
        new = {'SESSDATA': 'new', 'bili_jct': 'new-csrf'}
        self.assertTrue(self.reporter.submit(new, 11, 21, 12))
        new.clear()
        release.set()
        self.wait_idle()
        self.assertEqual([call.kwargs['cookies']['SESSDATA'] for call in post.call_args_list], ['fixture', 'new'])

    def test_api_rejection_suspends_account_without_exposing_errors(self):
        post = self.mock_http()
        for status, code in ((200, -101), (200, -111), (200, -352), (412, 0), (429, 0)):
            self.reporter.reset()
            post.reset_mock()
            post.return_value = Mock(status_code=status, json=lambda: {'code': code, 'message': 'fixture-secret'})
            self.assertTrue(self.reporter.submit(COOKIES, 11, 21, 11))
            self.wait_idle()
            self.assertFalse(self.reporter.submit(COOKIES, 11, 22, 42, force=True))
            post.assert_called_once()
            self.assertEqual(self.trace.call_args.kwargs['http_status'], status)
            self.assertNotIn('fixture', str(self.trace.call_args))

    def test_transport_failure_isolated_without_retries(self):
        post = self.mock_http()
        post.side_effect = http_api.requests.Timeout('fixture-secret')
        self.assertTrue(self.reporter.submit(COOKIES, 11, 21, 11))
        self.wait_idle()
        post.assert_called_once()
        self.assertNotIn('fixture', str(self.trace.call_args))
        post.side_effect = None
        self.assertTrue(self.reporter.submit(COOKIES, 12, 22, 25))
        self.wait_idle()
        self.assertEqual(post.call_count, 2)

    def test_worker_unavailable_does_not_break_playback_or_retain_cookies(self):
        post = self.mock_http()
        with patch.object(history.Thread, 'start', side_effect=RuntimeError('unavailable')):
            self.assertFalse(self.reporter.submit(COOKIES, 11, 21, 11))
        post.assert_not_called()
        self.assertFalse(self.reporter._pending)
        self.assertTrue(self.reporter.submit(COOKIES, 11, 21, 11))
        self.wait_idle()
        post.assert_called_once()

    def test_non_numeric_code_is_not_an_acknowledgement(self):
        post = self.mock_http()
        post.return_value.json = lambda: {'code': 'fixture-secret'}
        self.assertTrue(self.reporter.submit(COOKIES, 11, 21, 11))
        self.wait_idle()
        self.trace.assert_called_once()
        self.assertNotIn('fixture', str(self.trace.call_args))


if __name__ == '__main__':
    unittest.main()
