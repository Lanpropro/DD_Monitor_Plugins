"""Offline preparation-window error classification and retry behavior."""
import argparse
import errno
from http.client import IncompleteRead
import importlib.util
import os
from pathlib import Path
import socket
import ssl
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

parser = argparse.ArgumentParser()
parser.add_argument('--host', type=Path, required=True)
args, remaining = parser.parse_known_args()
sys.path.insert(0, str(args.host.resolve()))
os.environ.update(QT_QPA_PLATFORM='offscreen', DDM_NO_SAVE='1')
from PySide6.QtWidgets import QApplication

entry = Path(__file__).resolve().parents[1] / 'plugins/live_translate/plugin.py'
spec = importlib.util.spec_from_file_location('download_message_check', entry)
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)
from download_message_check import runtime_setup, setup_dialog
from download_message_check.setup_errors import failure_hint

APP = QApplication.instance() or QApplication([])


class DownloadMessageTests(unittest.TestCase):
    def test_failures_distinguish_network_storage_and_integrity_without_echoing_exception_text(self):
        private = 'private-test-token'
        for error, expected in (
            (URLError(socket.gaierror(-2, private)), '域名解析'),
            (URLError(ssl.SSLCertVerificationError(1, private)), '证书验证'),
            (URLError(ssl.SSLError(1, private)), 'TLS'),
            (URLError(TimeoutError(private)), '超时'),
            (URLError(ConnectionResetError(private)), '中断'),
            (IncompleteRead(b'private-test-token'), '中断'),
            (URLError(private), '无法连接'),
            (HTTPError(private, 407, private, {}, None), 'HTTP 407'),
            (URLError(OSError('Tunnel connection failed: 407 ' + private)), '代理要求身份验证'),
            (URLError(OSError('Tunnel connection failed: 403 ' + private)), '代理拒绝建立'),
            (HTTPError(private, 403, private, {}, None), 'HTTP 403'),
            (HTTPError(private, 503, private, {}, None), 'HTTP 503'),
            (PermissionError(private), '保存位置'),
            (OSError(errno.ENOSPC, private), '空间不足'),
            (ValueError('Unexpected model download range ' + private), '分段'),
            (ValueError('Unexpected model download size'), '大小'),
            (ValueError('checksum ' + private), '校验'),
            (RuntimeError(private), '反馈给维护者'),
        ):
            with self.subTest(expected=expected):
                message = failure_hint(error)
                self.assertIn(expected, message)
                self.assertNotIn(private, message)

    def test_first_wheel_failure_identifies_stage_file_and_source_and_allows_retry(self):
        private_url = 'https://private.invalid/redirect?token=private-test-token'
        failure = HTTPError(private_url, 403, 'private-test-token', {}, None)
        failure.download_host = 'pypi.tuna.tsinghua.edu.cn'
        failure.download_route = 'system'
        with tempfile.TemporaryDirectory() as folder:
            dialog = setup_dialog.SetupDialog(folder)
            try:
                dialog.show()
                APP.processEvents()
                with patch.object(runtime_setup.prepare, 'download', side_effect=failure) as fetch:
                    for host in ('pypi.tuna.tsinghua.edu.cn', 'files.pythonhosted.org'):
                        if host == 'files.pythonhosted.org':
                            failure.download_host = private_url
                        dialog.download.click()
                        until = time.monotonic() + 3
                        while dialog.job is not None and time.monotonic() < until:
                            APP.processEvents()
                            time.sleep(.01)
                        self.assertIsNone(dialog.job)
                        self.assertTrue(dialog.download.isEnabled())
                        self.assertTrue(dialog.existing.isEnabled())
                        message = dialog.status.text()
                        self.assertGreaterEqual(dialog.status.height(), dialog.status.heightForWidth(dialog.status.width()))
                        for value in ('准备识别运行库', runtime_setup.WHEELS[0][0], host, '系统手动代理', 'HTTP 403'):
                            self.assertIn(value, message)
                        for value in ('private-test-token', private_url, folder):
                            self.assertNotIn(value, message)
                    self.assertEqual(fetch.call_count, 2)
            finally:
                dialog.close()
                dialog.deleteLater()
                APP.processEvents()


if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0], *remaining])
