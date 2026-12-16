"""Check the official account controls; optionally check a fresh guest on the live homepage."""
import argparse
import asyncio
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
import unittest

from PySide6.QtCore import QCoreApplication
from PySide6.QtQml import QJSEngine


parser = argparse.ArgumentParser()
parser.add_argument('--host', required=True, type=Path)
parser.add_argument('--official-guest', action='store_true')
args, remaining = parser.parse_known_args()
sys.path[:0] = [str(args.host.resolve()), str(Path(__file__).resolve().parents[1] / 'plugins')]
from tencent_video_live.account_login import _ACCOUNT_CONTROL, _verify
from tencent_video_live.account_display import _DISPLAY_ACCOUNT


_PAGE = """
var location = {origin: f.origin || 'https://v.qq.com'};
function element(shown, text) {
    return {
        innerText: text || '',
        getClientRects: () => shown ? [{}] : [],
        getBoundingClientRect: () => ({x:0, y:0, width:32, height:32})
    };
}
var panel = element(f.panel !== false);
panel.querySelector = (selector) =>
    selector === '#mod_head_notice_trigger._checklogin' ? element(f.avatar) : null;
panel.querySelectorAll = (selector) => {
    if (selector === '.quick_login') return [element(f.guest)];
    if (selector === '[data-type="logout"],.common-card .logout')
        return [element(f.logout, '退出账号')];
    return [];
};
var document = {
    readyState: f.ready || 'complete',
    querySelector: (selector) => selector === '.quick_user' ? panel : null
};
var window = {};
if ('sdk' in f)
    window.txv = {login:{isLogin: () => {
        if (f.sdk === 'throw') throw new Error();
        return f.sdk;
    }}};
"""


class IdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def sample(self, **fixture):
        engine = QJSEngine()
        program = 'var f = ' + json.dumps(fixture) + ';' + _PAGE + _ACCOUNT_CONTROL
        result = engine.evaluate(program)
        self.assertFalse(result.isError(), result.toString())
        return result.toVariant()

    def test_sdk_and_visible_header_agree(self):
        self.assertEqual(self.sample(sdk=True, avatar=True), {'verified': True})
        self.assertEqual(self.sample(sdk=True, logout=True), {'verified': True})
        self.assertEqual(self.sample(sdk=False, guest=True), {'guest': True})

    def test_waits_for_visible_initialized_header(self):
        for fixture in ({'sdk': True}, {'sdk': True, 'avatar': True, 'panel': False},
                        {'sdk': False}, {'sdk': False, 'guest': True, 'ready': 'loading'},
                        {'sdk': True, 'avatar': True, 'origin': 'https://example.test'},
                        {'sdk': 'true', 'avatar': True}, {'sdk': 1, 'logout': True},
                        {'sdk': 'throw', 'guest': True}):
            with self.subTest(fixture=fixture):
                self.assertEqual(self.sample(**fixture), {})

    def test_conflicting_signals_do_not_replace_an_account(self):
        for fixture in ({'sdk': True, 'guest': True}, {'sdk': False, 'avatar': True},
                        {'sdk': True, 'guest': True, 'avatar': True},
                        {'sdk': False, 'guest': True, 'logout': True},
                        {'guest': True, 'logout': True}):
            with self.subTest(fixture=fixture):
                self.assertEqual(self.sample(**fixture), {})

    def test_older_header_uses_explicit_controls(self):
        self.assertEqual(self.sample(guest=True), {'guest': True})
        self.assertEqual(self.sample(logout=True), {'verified': True})
        self.assertEqual(self.sample(avatar=True), {'x': 16, 'y': 16})
        self.assertEqual(self.sample(), {})

    @unittest.skipUnless(shutil.which('node'), 'JavaScript runtime for async SDK fixtures')
    def test_only_current_video_id_and_nickname_leave_the_page(self):
        fixture = """
        const assert = require('node:assert/strict');
        const run = async (origin, signedIn, id, signsOut = false) => {
            const location = {origin};
            let reads = 0;
            const window = {txv: {login: {isLogin: () => signedIn, getLoginInfo: async () => {
                reads++;
                if (signsOut) signedIn = false;
                return {vuserid: id, userNick: 'fixture', unrelated: 'private fixture'};
            }}}};
            const result = await EXPRESSION;
            return [reads, result];
        };
        (async () => {
            const site = 'https://v.qq.com';
            assert.deepEqual(await run(site, true, '12345'), [1, {uid:'12345', uname:'fixture'}]);
            assert.deepEqual(await run(site, false, '12345'), [0, null]);
            assert.deepEqual(await run('https://example.test', true, '12345'), [0, null]);
            assert.deepEqual(await run(site, true, 12345, true), [1, null]);
            assert.deepEqual(await run(site, true, 2 ** 55), [1, null]);
        })().catch(e => { console.error(e); process.exitCode = 1; });
        """
        subprocess.run([shutil.which('node'), '-'], input=fixture.replace('EXPRESSION', _DISPLAY_ACCOUNT),
                       check=True, text=True, timeout=10)

    @unittest.skipUnless(args.official_guest, 'explicit live guest check')
    def test_fresh_official_guest(self):
        with TemporaryDirectory(prefix='ddm-tencent-identity-') as data:
            self.assertIs(asyncio.run(_verify(Path(data), Event())), False)


if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0], *remaining])
