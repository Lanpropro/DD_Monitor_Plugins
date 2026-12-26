"""Offline Douyu interaction contracts and per-tile lifecycle checks."""
import argparse
import asyncio
import importlib
import json
import os
import ssl
import struct
from pathlib import Path
import sys
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument("--host", type=Path, required=True)
parser.add_argument("--plugins-dir", type=Path, help="Check the host's installed development plugins")
args = parser.parse_args()
sys.path.insert(0, str(args.host.resolve()))
os.environ["DDM_NO_SAVE"] = "1"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import aiohttp
import requests
from PySide6.QtCore import Qt
from PySide6.QtGui import QHideEvent, QInputMethodEvent, QKeyEvent, QPalette
from PySide6.QtWidgets import QApplication, QWidget
from PySide6.QtTest import QTest
from ddm.plugins import PluginManager

APP = QApplication.instance() or QApplication([])
MANAGER = PluginManager(plugins_dir=str(args.plugins_dir or ROOT / "plugins"), enabled=["domestic_live"])
MANAGER.load()
assert "douyu" in MANAGER.platforms, MANAGER.summary
api = importlib.import_module("ddm_plugin_domestic_live.douyu_interaction")
ui = importlib.import_module("ddm_plugin_domestic_live.douyu_composer")
huya = importlib.import_module("ddm_plugin_domestic_live.huya_interaction")
receive = importlib.import_module("ddm_plugin_domestic_live.douyu_danmaku")


def catalog(*, price=10, gift_type=0, **changes):
    item = {"id": 20006, "name": "赞", "basicInfo": {"giftType": gift_type, "bizTag": ""},
            "priceInfo": {"price": price, "priceType": "YUCHI"}, "donateStatus": 1,
            "defaultSkinId": 12, "countLimit": 10}
    item.update(changes)
    return {"error": 0, "data": {"giftList": [item], "onceLimit": 500000}}


def response(data):
    result = Mock(is_redirect=False)
    result.json.return_value = data
    result.__enter__ = Mock(return_value=result)
    result.__exit__ = Mock(return_value=False)
    return result


def cookie_jar():
    jar = requests.cookies.RequestsCookieJar()
    for name, value in {"acf_ccn": "csrf", "acf_username": "synthetic",
                        "acf_auth_wl": "not-real", "dy_did": "fixture-device"}.items():
        jar.set(name, value, domain=".douyu.com", path="/")
    return jar


class APITests(unittest.TestCase):
    def client(self, *, changed=False):
        session = Mock(cookies=cookie_jar(), headers={})
        session.__enter__ = Mock(return_value=session)
        session.__exit__ = Mock(return_value=False)
        session.get.side_effect = [response({"error": 0, "msg": {"uid": "42"}}),
                                   response(catalog(price=11 if changed else 10)),
                                   response({"error": 0})]
        session.post.return_value = response({"error": 0, "data": {"num": 2}})
        return api.DouyuAPI(cookie_jar(), session_factory=lambda: session), session

    def test_room_validation(self):
        self.assertEqual(api.room_number("douyu:9999"), "9999")
        for room in ("huya:9999", "0", "9999/other", "１２３", "https://www.douyu.com/9999"):
            with self.assertRaises(api.InteractionError):
                api.room_number(room)

    def test_web_cookie_scopes_include_www_but_exclude_message_and_passport(self):
        jar = cookie_jar()
        for domain, value in ((".douyu.com", "root"), ("www.douyu.com", "web"),
                              ("msg.douyu.com", "message"), ("passport.douyu.com", "passport")):
            jar.set("acf_dmjwt_token", value, domain=domain, path="/")
        jar.set("private", "wrong-path", domain="www.douyu.com", path="/other")
        jar.set("expired", "old", domain="www.douyu.com", path="/", expires=1)
        cookies = api.web_cookies(jar, "douyu:473252")
        self.assertEqual(cookies["acf_dmjwt_token"], "web")
        self.assertNotIn("private", cookies)
        self.assertNotIn("expired", cookies)
        self.assertEqual(cookies["dy_did"], "fixture-device")

    def test_gift_price_skin_limits_and_special_flow(self):
        gift = api.gift_catalog(catalog())[0]
        self.assertEqual((gift.id, gift.skin_id, gift.maximum), (20006, 12, 10))
        self.assertEqual(gift.cost(6), "0.6 鱼翅")
        self.assertTrue(api.gift_catalog(catalog(gift_type=6))[0].disabled)
        self.assertTrue(api.gift_catalog(catalog(donateStatus=0))[0].disabled)

    def test_json_string_data_and_malformed_catalog(self):
        import json
        payload = catalog()
        payload["data"] = json.dumps(payload["data"])
        self.assertEqual(len(api.gift_catalog(payload)), 1)
        with self.assertRaises(api.InteractionError):
            api.gift_catalog({"error": 0, "data": []})

    def test_default_skin_name_and_image_follow_official_catalog(self):
        payload = catalog()
        payload["data"]["skinData"] = {"12": {"skinName": "皮肤礼物",
            "picUrlPrefix": "https://gfs-op.douyucdn.cn/dygift",
            "giftPic": [{"type": "image/png", "src": "/gift.png"}]}}
        gift = api.gift_catalog(payload)[0]
        self.assertEqual(gift.name, "皮肤礼物")
        self.assertEqual(gift.image, "https://gfs-op.douyucdn.cn/dygift/gift.png")
        payload["data"]["skinData"]["12"]["isFace"] = 1
        self.assertTrue(api.gift_catalog(payload)[0].disabled)

    def test_foreign_thumbnail_not_loaded(self):
        payload = catalog()
        payload["data"]["giftList"][0]["basicInfo"]["giftPic"] = [
            {"type": "image/png", "src": "https://foreign.invalid/gift.png"}]
        self.assertEqual(api.gift_catalog(payload)[0].image, "")

    def test_categories_keep_official_order_memberships_and_empty_tabs(self):
        payload = catalog(tabIds=[1, 4])
        payload["data"]["tabs"] = [{"id": 1, "name": "礼物"}, {"id": 2, "name": "特权"},
                                    {"id": 4, "name": "钻粉"}, {"id": 5, "name": "粉丝团"}]
        gifts = api.gift_catalog(payload)
        tabs = api.gift_tabs(payload, gifts)
        self.assertEqual([tab.name for tab in tabs], ["礼物", "特权", "钻粉", "粉丝团"])
        self.assertEqual([len(tab.items) for tab in tabs], [1, 0, 1, 0])
        self.assertIs(tabs[0].items[0], tabs[2].items[0])

    def test_unknown_category_membership_stays_visible_in_first_tab(self):
        payload = catalog(tabIds=[999])
        payload["data"]["tabs"] = [{"id": 1, "name": "礼物"}]
        gifts = api.gift_catalog(payload)
        self.assertEqual(api.gift_tabs(payload, gifts)[0].items, gifts)

    def test_wallet_supports_header_gold_object_and_exact_decimal_display(self):
        wallet = api.wallet_data({"error": 0, "msg": {"gold": {"gold": "1234", "ngb": 900}, "silver": "214"}})
        self.assertEqual(wallet, api.Wallet(1234, 214))
        self.assertEqual(api.format_yuchi(wallet.yuchi), "12.34")
        self.assertEqual(api.wallet_data({"error": 0, "msg": {"gold": "0", "silver": 0}}), api.Wallet(0, 0))

    def test_missing_wallet_is_not_reported_as_zero(self):
        for msg in ({"silver": 5}, {"gold": 0}, {"gold": -1, "silver": 0}, {"gold": True, "silver": 0}):
            with self.assertRaises(api.InteractionError):
                api.wallet_data({"error": 0, "msg": msg})

    def test_panel_reads_balance_over_http_without_new_gateway_login(self):
        client, session = self.client()
        session.get.side_effect = [response(catalog()), response({"error": 0, "msg": {"gold": 0, "silver": 214}})]
        panel = client.gift_panel("douyu:9999")
        self.assertEqual(panel.wallet, api.Wallet(0, 214))
        self.assertEqual(len(panel.gifts), 1)
        self.assertEqual(session.get.call_args.args[0], api.BASE + "/lapi/member/api/getInfo")
        session.post.assert_not_called()

    def test_wallet_only_refresh_does_not_fetch_gift_catalog(self):
        client, session = self.client()
        session.get.side_effect = [response({"error": 0, "msg": {"gold": 100, "silver": 214}})]
        self.assertEqual(client.wallet("9999"), api.Wallet(100, 214))
        session.get.assert_called_once()
        self.assertEqual(session.get.call_args.args[0], api.BASE + "/lapi/member/api/getInfo")
        session.post.assert_not_called()

    def test_balance_failure_does_not_discard_public_gifts(self):
        client, session = self.client()
        session.get.side_effect = [response(catalog()), requests.Timeout("private detail")]
        panel = client.gift_panel("9999")
        self.assertEqual(len(panel.gifts), 1)
        self.assertIsNone(panel.wallet)
        self.assertIn("余额读取失败", panel.wallet_error)
        self.assertNotIn("private", panel.wallet_error)

    def test_panel_cancellation_after_catalog_prevents_account_read(self):
        client, session = self.client()
        session.get.side_effect = [response(catalog())]
        cancelled = iter([False, True])
        with self.assertRaises(api.InteractionError):
            client.gift_panel("9999", lambda: next(cancelled))
        self.assertEqual(session.get.call_count, 1)

    def test_cancel_after_account_reads_never_spends(self):
        client, session = self.client()
        calls = [False, True]
        with self.assertRaises(api.InteractionError):
            client.send_gift("9999", api.gift_catalog(catalog())[0], 2, lambda: calls.pop(0))
        session.post.assert_not_called()

    def test_gift_send_exact_web_contract_no_retry(self):
        client, session = self.client()
        client.send_gift("douyu:9999", api.gift_catalog(catalog())[0], 2)
        session.post.assert_called_once()
        call = session.post.call_args
        self.assertEqual(call.args, (api.DONATE,))
        self.assertEqual(call.kwargs["data"], {"giftId": 20006, "giftCount": 2,
            "roomId": "9999", "skinId": 12, "bizExt": "{}", "ctn": "csrf"})
        self.assertFalse(call.kwargs["allow_redirects"])

    def test_gift_csrf_can_be_a_www_host_cookie(self):
        client, session = self.client()
        session.cookies.clear(".douyu.com", "/", "acf_ccn")
        session.cookies.set("acf_ccn", "web-csrf", domain="www.douyu.com", path="/")
        client.send_gift("9999", api.gift_catalog(catalog())[0], 2)
        self.assertEqual(session.post.call_args.kwargs["data"]["ctn"], "web-csrf")

    def test_text_http_stages_share_one_budget(self):
        client, session = self.client()
        session.post.return_value = response({"error": 0, "data": {"wss": [
            {"domain": "wsproxy.douyu.com", "port": 6671}]}})
        phases = []
        with patch.object(api, "send_chat", new=AsyncMock(return_value="ack")) as send:
            self.assertEqual(client.send_text("9999", "hello", progress=phases.append), api.ChatReceipt("42", "我", "hello"))
            self.assertLessEqual(send.call_args.kwargs["timeout"], api.CHAT_SEND_TIMEOUT)
            self.assertGreater(send.call_args.kwargs["timeout"], 0)
        self.assertEqual(phases, ["account", "gateway"])
        self.assertEqual(session.get.call_args.kwargs["timeout"], (2, 3))
        self.assertEqual(session.post.call_args.kwargs["timeout"], (2, 3))

    def test_account_timeout_never_connects_gateway(self):
        client, session = self.client()
        session.get.side_effect = requests.Timeout("sensitive request details")
        with self.assertRaisesRegex(api.InteractionError, "账号确认超时，本次未发送") as caught:
            client.send_text("9999", "hello")
        self.assertNotIn("sensitive", str(caught.exception))
        session.post.assert_not_called()

    def test_exhausted_preparation_budget_never_starts_websocket(self):
        client, session = self.client()
        with patch.object(api.time, "monotonic", side_effect=[0, 0, 13]), \
                patch.object(api, "send_chat", new=AsyncMock()) as send:
            with self.assertRaisesRegex(api.InteractionError, "准备超时，本次未发送"):
                client.send_text("9999", "hello")
        session.post.assert_not_called()
        send.assert_not_called()

    def test_changed_price_never_spends(self):
        client, session = self.client(changed=True)
        with self.assertRaisesRegex(api.InteractionError, "已变化"):
            client.send_gift("9999", api.gift_catalog(catalog())[0], 2)
        session.post.assert_not_called()

    def test_logged_out_never_spends(self):
        client, session = self.client()
        session.get.side_effect = [response({"error": 901})]
        with self.assertRaisesRegex(api.InteractionError, "未登录"):
            client.send_gift("9999", api.gift_catalog(catalog())[0], 2)
        session.post.assert_not_called()

    def test_cancel_never_spends(self):
        client, session = self.client()
        with self.assertRaises(api.InteractionError):
            client.send_gift("9999", api.gift_catalog(catalog())[0], 2, lambda: True)
        session.post.assert_not_called()

    def test_timeout_gift_result_unknown_and_never_retried(self):
        client, session = self.client()
        session.post.side_effect = requests.Timeout("secret URL must not escape")
        with self.assertRaisesRegex(api.InteractionError, "结果未确认") as caught:
            client.send_gift("9999", api.gift_catalog(catalog())[0], 2)
        self.assertNotIn("secret", str(caught.exception))
        self.assertEqual(session.post.call_count, 1)

    def test_gift_redirect_not_followed(self):
        client, session = self.client()
        session.post.return_value.is_redirect = True
        with self.assertRaisesRegex(api.InteractionError, "结果未确认"):
            client.send_gift("9999", api.gift_catalog(catalog())[0], 2)
        self.assertEqual(session.post.call_count, 1)

    def test_invalid_quantity_and_special_gift_never_spend(self):
        for gift, count in ((api.gift_catalog(catalog())[0], 0),
                            (api.gift_catalog(catalog())[0], True),
                            (api.gift_catalog(catalog())[0], 11),
                            (api.gift_catalog(catalog(gift_type=6))[0], 1)):
            client, session = self.client()
            with self.assertRaises(api.InteractionError):
                client.send_gift("9999", gift, count)
            session.post.assert_not_called()

    def test_packet_escaping_round_trip(self):
        values = {"type": "chatmessage", "content": "a/@=b你好"}
        self.assertEqual(api.douyu_messages(bytearray(api.packet(values))), [values])


class FakeSocket:
    def __init__(self, events):
        self.events, self.sent = events, []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def send_bytes(self, data):
        self.sent.extend(api.douyu_messages(bytearray(data)))

    def __aiter__(self):
        async def messages():
            for event in self.events:
                if event is None:
                    await asyncio.Future()
                yield SimpleNamespace(type=aiohttp.WSMsgType.BINARY,
                                      data=event if isinstance(event, bytes) else api.packet(event))
        return messages()


class ChatTests(unittest.TestCase):
    def test_gateway_tls_keeps_verification_and_enables_rsa_gcm(self):
        context = api.chat_ssl_context()
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertGreaterEqual(context.minimum_version, ssl.TLSVersion.TLSv1_2)
        suites = {cipher["name"] for cipher in context.get_ciphers()}
        self.assertTrue({"AES128-GCM-SHA256", "AES256-GCM-SHA384"} <= suites)

    def send(self, events, cookies=None, *, timeout=api.CHAT_SEND_TIMEOUT):
        socket = FakeSocket(events)
        self.socket = socket
        self.phases = []
        class Client:
            def __init__(self, **kwargs):
                pass
            async def __aenter__(self):
                return self
            async def __aexit__(self, *args):
                return False
            def ws_connect(self, *args, **kwargs):
                assert kwargs["ssl"].verify_mode == ssl.CERT_REQUIRED
                assert kwargs["ssl"].check_hostname
                assert kwargs["timeout"].ws_close <= 0.25
                return socket
        return asyncio.run(api.send_chat({"domain": "wsproxy.douyu.com", "port": 6673},
            "9999", "42", "hello/@", cookies if cookies is not None else
            {"acf_username": "fixture", "acf_auth_wl": "fake", "dy_did": "fixture"},
            lambda: False, client_factory=Client, timeout=timeout, progress=self.phases.append))

    def test_send_waits_for_matching_login_and_ack(self):
        self.assertEqual(self.send([{"type": "loginres", "userid": "42"},
                                    {"type": "chatres", "res": "0"}]), "斗鱼已返回发送回执")
        self.assertEqual([e["type"] for e in self.socket.sent], ["loginreq", "chatmessage"])
        self.assertEqual(self.socket.sent[1]["content"], "hello/@")

    def test_modern_jwt_login_does_not_require_legacy_password(self):
        self.send([{"type": "loginres", "userid": "42"}, {"type": "chatres", "res": "0"}],
                  {"acf_username": "fixture", "acf_dmjwt_token": "fixture-jwt", "dy_did": "fixture"})
        self.assertEqual(self.socket.sent[0]["jwt"], "fixture-jwt")
        self.assertEqual(self.socket.sent[0]["password"], "")

    def test_missing_gateway_token_is_not_misreported_as_expired_login(self):
        with self.assertRaises(api.InteractionError) as caught:
            self.send([], {"dy_did": "fixture", "acf_username": "fixture"})
        self.assertNotIsInstance(caught.exception, api.LoginRequired)
        self.assertNotIn("重新登录", str(caught.exception))

    def test_wrong_login_never_sends_text(self):
        with self.assertRaises(api.InteractionError):
            self.send([{"type": "loginres", "userid": "0"}])
        self.assertEqual(len(self.socket.sent), 1)

    def test_new_gateway_challenge_stops_without_text(self):
        with self.assertRaisesRegex(api.InteractionError, "新版校验"):
            self.send([{"type": "livres"}])
        self.assertEqual(len(self.socket.sent), 1)

    def test_chat_echo_does_not_claim_success(self):
        with self.assertRaisesRegex(api.InteractionError, "未确认"):
            self.send([{"type": "loginres", "userid": "42"}, {"type": "chatmsg", "txt": "hello/@"}])

    def test_duplicate_login_does_not_send_twice(self):
        self.send([{"type": "loginres", "userid": "42"}, {"type": "loginres", "userid": "42"},
                   {"type": "chatres", "res": "0"}])
        self.assertEqual(len(self.socket.sent), 2)

    def test_server_refusal_keeps_failure(self):
        with self.assertRaisesRegex(api.InteractionError, "拒绝弹幕"):
            self.send([{"type": "loginres", "userid": "42"}, {"type": "chatres", "res": "308"}])

    def test_login_batch_notice_cannot_acknowledge_later_write(self):
        batch = api.packet({"type": "loginres", "userid": "42"}) + api.packet({"type": "chatres", "res": "0"})
        with self.assertRaisesRegex(api.InteractionError, "未确认"):
            self.send([batch])

    def test_other_room_ack_cannot_claim_delivery(self):
        with self.assertRaisesRegex(api.InteractionError, "未确认"):
            self.send([{"type": "loginres", "userid": "42"},
                       {"type": "chatres", "res": "0", "rid": "100"}])

    def test_ack_text_is_not_required_to_equal_original(self):
        result = self.send([{"type": "loginres", "userid": "42"},
                            {"type": "chatres", "res": "0", "txt": "normalized reply metadata"}])
        self.assertEqual(result, "斗鱼已返回发送回执")

    def test_error_reply_text_does_not_get_ignored(self):
        with self.assertRaisesRegex(api.InteractionError, "代码 308"):
            self.send([{"type": "loginres", "userid": "42"},
                       {"type": "chatres", "res": "308", "txt": "server explanation"}])

    def test_missing_ack_has_bounded_wait_and_no_retry(self):
        started = time.monotonic()
        with self.assertRaisesRegex(api.InteractionError, "结果未确认"):
            self.send([{"type": "loginres", "userid": "42"}, None], timeout=.03)
        self.assertLess(time.monotonic() - started, .5)
        self.assertEqual(len(self.socket.sent), 2)
        self.assertIn("wait_ack", self.phases)


class UITests(unittest.TestCase):
    def setUp(self):
        self.parent = QWidget()
        self.owner = SimpleNamespace(platform=SimpleNamespace(kind="douyu", _playback_cookies=lambda: cookie_jar()),
            context=SimpleNamespace(notify=Mock(), request_login=Mock()), sending=False, requests=set())
        def retire(request):
            request.wait()
            self.owner.requests.discard(request)
            request.deleteLater()
        self.owner.retire = retire
        self.widget = ui.DouyuComposer(self.owner, self.parent)
        self.widget.set_room({"room_id": "douyu:9999", "platform": "douyu", "uname": "Synthetic"})

    def tearDown(self):
        self.widget.shutdown()
        self.parent.close()
        self.parent.deleteLater()
        APP.processEvents()

    def test_quantity_has_visible_increment_decrement_and_limits(self):
        popup = ui.GiftPopup(self.widget)
        self.widget.popup = popup
        gift = api.Gift(1, "赞", 10, "YUCHI", 0, 3)
        popup.choose(gift)
        self.assertEqual(popup.quantity.buttonSymbols(), ui.QSpinBox.NoButtons)
        self.assertFalse(popup.decrease.isEnabled())
        self.assertEqual(popup.increase.text(), "+")
        self.assertEqual(popup.decrease.text(), "−")
        popup.increase.click()
        self.assertEqual(popup.quantity.value(), 2)
        popup.increase.click()
        self.assertFalse(popup.increase.isEnabled())
        popup.decrease.click()
        self.assertEqual(popup.quantity.value(), 2)
        self.assertIn("减少", popup.decrease.toolTip())
        self.assertIn("增加", popup.increase.accessibleName())

    def test_composer_text_and_placeholder_follow_live_theme_switch(self):
        from ddm import theme
        try:
            for mode in ("dark", "light", "dark"):
                theme.apply(mode)
                self.widget.show()
                self.widget.edit.ensurePolished()
                APP.processEvents()
                palette = self.widget.edit.palette()
                self.assertEqual(palette.color(QPalette.Text), theme.qcolor(theme.TEXT1))
                self.assertEqual(palette.color(QPalette.PlaceholderText), theme.qcolor(theme.TEXT3))
        finally:
            theme.apply("dark")

    def test_only_acknowledged_current_room_text_reaches_receiver(self):
        received = Mock()
        self.widget.chat_relay.confirmed.connect(received)
        key = self.widget.snapshot()
        receipt = api.ChatReceipt("42", "测试用户", "hello")
        self.widget.completed(object(), (key, "text", "hello", dict(self.widget.room)), api.InteractionError("timeout"))
        received.assert_not_called()
        self.widget.completed(object(), (("douyu:123", key[1]), "text", "hello", {}), receipt)
        received.assert_not_called()
        self.widget.completed(object(), (key, "text", "hello", dict(self.widget.room)), receipt)
        received.assert_called_once_with("douyu:9999", receipt)

    def test_unsupported_rooms_hidden(self):
        self.widget.set_room({"room_id": "huya:9999", "platform": "huya"})
        self.assertTrue(self.widget.isHidden())

    def test_switch_room_cancels_request_and_clears_draft(self):
        request = SimpleNamespace(cancelled=threading.Event())
        self.widget.pending = request
        self.widget.edit.setText("old")
        self.widget.set_room({"room_id": "douyu:100", "platform": "douyu"})
        self.assertTrue(request.cancelled.is_set())
        self.assertEqual(self.widget.edit.text(), "")

    def test_stale_result_cannot_clear_new_room_draft(self):
        key, room = self.widget.snapshot(), dict(self.widget.room)
        self.widget.set_room({"room_id": "douyu:100", "platform": "douyu"})
        self.widget.edit.setText("new")
        self.widget.completed(object(), (key, "text", "old", room), "sent")
        self.assertEqual(self.widget.edit.text(), "new")

    def test_account_change_cannot_clear_draft(self):
        key, room = self.widget.snapshot(), dict(self.widget.room)
        self.widget.edit.setText("keep")
        self.owner.platform._playback_cookies = lambda: requests.cookies.RequestsCookieJar()
        self.widget.completed(object(), (key, "text", "keep", room), "sent")
        self.assertEqual(self.widget.edit.text(), "keep")

    def test_failed_send_preserves_draft(self):
        self.widget.edit.setText("keep")
        self.widget.completed(object(), (self.widget.snapshot(), "text", "keep", dict(self.widget.room)),
                              api.InteractionError("not sent"))
        self.assertEqual(self.widget.edit.text(), "keep")

    def test_success_clears_draft_without_notification(self):
        self.widget.edit.setText("sent")
        self.widget.completed(object(), (self.widget.snapshot(), "text", "sent", dict(self.widget.room)),
                              "斗鱼已返回发送回执")
        self.assertEqual(self.widget.edit.text(), "")
        self.owner.context.notify.assert_not_called()

    def test_gift_success_does_not_raise_notification(self):
        self.widget.completed(object(), (self.widget.snapshot(), "gift", "", dict(self.widget.room)), {})
        self.owner.context.notify.assert_not_called()

    def test_enter_and_keypad_enter_reach_send(self):
        self.parent.show()
        self.widget.show()
        self.widget.edit.setText("native Enter")
        self.widget.edit.setFocus()
        APP.processEvents()
        with patch.object(self.widget, "start") as start:
            QTest.keyClick(self.widget.edit, Qt.Key_Return)
            self.assertEqual(start.call_count, 1)
            QTest.keyClick(self.widget.edit, Qt.Key_Enter)
            self.assertEqual(start.call_count, 2)

    def test_committed_ime_enter_sends_after_candidate_confirmation(self):
        self.widget.edit.inputMethodEvent(QInputMethodEvent("拼", []))
        commit = QInputMethodEvent()
        commit.setCommitString("拼")
        self.widget.edit.inputMethodEvent(commit)
        with patch.object(self.widget, "start") as start:
            QTest.keyClick(self.widget.edit, Qt.Key_Return)
            start.assert_called_once()

    def test_pending_send_keeps_focus_and_releases_for_next_enter(self):
        self.parent.show()
        self.widget.show()
        self.parent.activateWindow()
        self.widget.edit.setText("first")
        self.widget.edit.setFocus()
        APP.processEvents()
        with patch.object(ui.Request, "start"):
            self.widget.send_text()
        request = self.widget.pending
        self.assertTrue(self.widget.isEnabled())
        self.assertTrue(self.widget.edit.isReadOnly())
        self.assertTrue(self.widget.edit.hasFocus())
        self.widget.completed(request, request.key, "斗鱼已返回发送回执")
        self.assertFalse(self.widget.edit.isReadOnly())
        self.assertTrue(self.widget.edit.hasFocus())
        self.widget.edit.setText("second")
        with patch.object(self.widget, "start") as start:
            QTest.keyClick(self.widget.edit, Qt.Key_Return)
            start.assert_called_once()
        self.owner.requests.discard(request)
        request.deleteLater()

    def test_worker_failure_restores_button_and_preserves_text(self):
        self.widget.edit.setText("keep after timeout")
        def fail(room, text, cancelled, *, progress):
            progress("wait_ack")
            raise api.InteractionError("弹幕发送结果未确认，请在直播间核对后再试")
        with patch.object(api.DouyuAPI, "send_text", side_effect=fail):
            self.widget.send_text()
            deadline = time.monotonic() + 1
            while self.widget.pending is not None and time.monotonic() < deadline:
                QTest.qWait(5)
            QTest.qWait(10)
        self.assertIsNone(self.widget.pending)
        self.assertEqual(self.widget.send.text(), "发送")
        self.assertTrue(self.widget.send.isEnabled())
        self.assertFalse(self.widget.edit.isReadOnly())
        self.assertFalse(self.owner.sending)
        self.assertEqual(self.widget.edit.text(), "keep after timeout")

    def test_progress_log_excludes_message_and_credentials(self):
        self.owner.context.log = Mock()
        self.widget.edit.setText("private draft")
        with patch.object(ui.Request, "start"):
            self.widget.send_text()
        request = self.widget.pending
        self.widget.progress(request, "wait_ack")
        logged = self.owner.context.log.call_args.args[0]
        self.assertIn("阶段=wait_ack", logged)
        self.assertNotIn("private draft", logged)
        self.assertNotIn("not-real", logged)
        self.widget.completed(request, request.key, "ack")
        self.owner.requests.discard(request)
        request.deleteLater()

    def test_picker_and_buttons_use_bili_visual_primitives(self):
        popup = ui.GiftPopup(self.widget)
        self.widget.popup = popup
        self.assertIsInstance(popup, ui.AnchoredPopup)
        self.assertEqual(popup.size().width(), 400)
        self.assertEqual(self.widget.gifts.size().width(), 24)
        self.assertEqual(self.widget.send.objectName(), "TileCtrl")
        from ddm.continuous_corners import source_stylesheet
        self.assertEqual(source_stylesheet(popup.styleSheet()), ui.picker_style())

    def test_expired_login_action_opens_douyu_reauthentication(self):
        self.widget.completed(object(), (self.widget.snapshot(), "text", "keep", dict(self.widget.room)),
                              api.LoginRequired("斗鱼未登录，请重新登录"))
        callback = self.owner.context.notify.call_args.kwargs["on_click"]
        self.assertTrue(callable(callback))
        self.owner.context.request_login.assert_not_called()
        callback()
        self.owner.context.request_login.assert_called_once_with("douyu", reauthenticate=True)

    def test_gateway_error_does_not_request_reauthentication(self):
        self.widget.completed(object(), (self.widget.snapshot(), "text", "keep", dict(self.widget.room)),
                              api.InteractionError("互动网关令牌尚未取得"))
        self.assertIsNone(self.owner.context.notify.call_args.kwargs["on_click"])
        self.owner.context.request_login.assert_not_called()

    def test_gift_picker_does_not_send_on_selection(self):
        popup = ui.GiftPopup(self.widget)
        self.widget.popup = popup
        gift = api.gift_catalog(catalog())[0]
        popup.set_gifts((gift,))
        with patch.object(self.widget, "send_gift") as send:
            popup.choose(gift)
            popup.quantity.setValue(2)
            self.assertIn("0.2 鱼翅", popup.summary.text())
            send.assert_not_called()

    def test_panel_categories_switch_without_leaking_selection(self):
        popup = ui.GiftPopup(self.widget)
        self.widget.popup = popup
        gift = api.gift_catalog(catalog())[0]
        panel = api.GiftPanel((gift,), (api.GiftTab(1, "礼物", (gift,)), api.GiftTab(2, "特权", ())), api.Wallet(200, 214))
        popup.set_panel(panel)
        self.assertEqual([popup.tabs.tabText(i) for i in range(popup.tabs.count())], ["礼物", "特权"])
        self.assertIn("鱼丸：214", popup.wallet_label.text())
        self.assertIn("鱼翅：2", popup.wallet_label.text())
        popup.choose(gift)
        previous_card = popup.grid.itemAt(0).widget()
        previous_card.show()
        popup.tabs.setCurrentIndex(1)
        self.assertEqual(popup.grid.count(), 0)
        self.assertTrue(previous_card.isHidden())
        self.assertIsNone(popup.selected)
        self.assertFalse(popup.send.isEnabled())
        popup.set_panel(panel)
        self.assertEqual(popup.tabs.tabData(popup.tabs.currentIndex()), 2)

    def test_wallet_update_keeps_gift_cards_selection_quantity_and_category(self):
        popup = ui.GiftPopup(self.widget)
        self.widget.popup = popup
        gift = api.gift_catalog(catalog())[0]
        tabs = (api.GiftTab(1, "礼物", (gift,)), api.GiftTab(2, "特权", (gift,)))
        popup.set_panel(api.GiftPanel((gift,), tabs, api.Wallet(200, 214)))
        popup.tabs.setCurrentIndex(1)
        popup.choose(gift)
        popup.quantity.setValue(6)
        card = popup.grid.itemAt(0).widget()
        with patch.object(popup, "set_gifts") as rebuild, patch.object(popup, "stop_images") as stop:
            popup.set_panel(api.GiftPanel((gift,), tabs, api.Wallet(300, 114)))
            rebuild.assert_not_called()
            stop.assert_not_called()
        self.assertIs(popup.grid.itemAt(0).widget(), card)
        self.assertIs(popup.selected, gift)
        self.assertEqual(popup.quantity.value(), 6)
        self.assertEqual(popup.tabs.tabData(popup.tabs.currentIndex()), 2)
        self.assertIn("鱼丸：114", popup.wallet_label.text())

    def test_temporarily_hiding_picker_does_not_cancel_retained_images(self):
        popup = ui.GiftPopup(self.widget)
        self.widget.popup = popup
        reply = Mock()
        popup.images.add(reply)
        popup.hideEvent(QHideEvent())
        reply.abort.assert_not_called()
        self.widget.shutdown()
        reply.abort.assert_called_once()

    def test_balance_completion_does_not_clear_another_tile_send_lock(self):
        popup = ui.GiftPopup(self.widget)
        self.widget.popup = popup
        self.owner.sending = True
        self.widget.completed(object(), (self.widget.snapshot(), "wallet", "", dict(self.widget.room)), api.Wallet(100, 214))
        self.assertTrue(self.owner.sending)
        self.assertEqual(popup.wallet, api.Wallet(100, 214))
        self.owner.context.notify.assert_not_called()

    def test_wallet_error_keeps_cards_and_does_not_report_send_failure(self):
        popup = ui.GiftPopup(self.widget)
        self.widget.popup = popup
        gift = api.gift_catalog(catalog())[0]
        popup.set_panel(api.GiftPanel((gift,), (api.GiftTab(1, "礼物", (gift,)),), api.Wallet(100, 214)))
        popup.choose(gift)
        card = popup.grid.itemAt(0).widget()
        self.widget.completed(object(), (self.widget.snapshot(), "wallet", "", dict(self.widget.room)), api.InteractionError("余额暂不可用"))
        self.assertIs(popup.grid.itemAt(0).widget(), card)
        self.assertIs(popup.selected, gift)
        self.assertEqual(popup.wallet_label.text(), "余额：未知")
        self.owner.context.notify.assert_not_called()

    def test_zero_balance_disables_confirm_and_keeps_card_inspectable(self):
        popup = ui.GiftPopup(self.widget)
        self.widget.popup = popup
        gift = api.gift_catalog(catalog())[0]
        popup.set_panel(api.GiftPanel((gift,), (api.GiftTab(1, "礼物", (gift,)),), api.Wallet(0, 214)))
        popup.choose(gift)
        self.assertFalse(popup.send.isEnabled())
        self.assertEqual(popup.send.toolTip(), "余额不足")
        with patch.object(self.widget, "send_gift") as send:
            popup.confirm()
            send.assert_not_called()
        self.assertTrue(popup.grid.itemAt(0).widget().isEnabled())

    def test_balance_failure_shows_unknown_and_room_change_clears_balance(self):
        popup = ui.GiftPopup(self.widget)
        self.widget.popup = popup
        popup.set_panel(api.GiftPanel((), (), None, "余额读取失败"))
        self.assertEqual(popup.wallet_label.text(), "余额：未知")
        popup.set_panel(api.GiftPanel((), (), api.Wallet(100, 214)))
        self.widget.set_room({"room_id": "douyu:100", "platform": "douyu"})
        self.assertIsNone(popup.wallet)
        self.assertEqual(popup.tabs.count(), 0)
        self.assertEqual(popup.wallet_label.text(), "余额：未知")

    def test_gift_confirm_button_has_bili_control_height_and_bounded_width(self):
        popup = ui.GiftPopup(self.widget)
        self.widget.popup = popup
        self.assertEqual(popup.send.height(), ui.theme.TILE_CONTROL_HEIGHT)
        self.assertEqual(popup.send.width(), 96)
        self.assertEqual(popup.send.objectName(), "TileCtrl")
        self.assertEqual(popup.quantity.height(), popup.send.height())

    def test_gift_success_refreshes_visible_balance_without_notification(self):
        popup = ui.GiftPopup(self.widget)
        self.widget.popup = popup
        with patch.object(popup, "isVisible", return_value=True), \
                patch.object(self.widget, "refresh_wallet") as refresh, patch.object(self.widget, "load_gifts") as catalog_refresh:
            self.widget.completed(object(), (self.widget.snapshot(), "gift", "", dict(self.widget.room)), {})
            refresh.assert_called_once()
            catalog_refresh.assert_not_called()
        self.owner.context.notify.assert_not_called()

    def test_gift_confirmation_has_clear_transaction_fields_and_safe_default(self):
        gift = api.Gift(7, "100鱼丸", 100, "YUWAN", 0, 10)
        room = {"room_id": "douyu:6979222", "uname": "玩机器、Machine <主播>"}
        dialog = ui.GiftConfirmDialog(room, gift, 1, api.Wallet(0, 214), self.parent)
        try:
            self.assertEqual(dialog.recipient.text(), room["uname"])
            self.assertEqual(dialog.recipient.textFormat(), Qt.PlainText)
            self.assertEqual(dialog.room_label.text(), "斗鱼房间 6979222")
            self.assertEqual(dialog.gift_label.text(), "100鱼丸")
            self.assertEqual(dialog.quantity_label.text(), "1")
            self.assertEqual(dialog.cost_label.text(), "100 鱼丸")
            self.assertEqual(dialog.cancel.text(), "取消")
            self.assertEqual(dialog.confirm.text(), "确认赠送")
            self.assertTrue(dialog.cancel.isDefault())
            self.assertFalse(dialog.confirm.autoDefault())
        finally:
            dialog.deleteLater()

    def test_cancelled_confirmation_never_sends(self):
        popup = ui.GiftPopup(self.widget)
        self.widget.popup = popup
        gift = api.gift_catalog(catalog())[0]
        popup.set_gifts((gift,))
        popup.choose(gift)
        with patch.object(ui.GiftConfirmDialog, "exec", return_value=ui.QDialog.Rejected), \
                patch.object(self.widget, "send_gift") as send:
            popup.confirm()
            send.assert_not_called()

    def test_account_change_during_confirmation_prevents_spending(self):
        popup = ui.GiftPopup(self.widget)
        self.widget.popup = popup
        gift = api.gift_catalog(catalog())[0]
        popup.set_gifts((gift,))
        popup.choose(gift)
        def accept_after_account_change():
            self.owner.platform._playback_cookies = lambda: requests.cookies.RequestsCookieJar()
            return ui.QDialog.Accepted
        with patch.object(ui.GiftConfirmDialog, "exec", side_effect=accept_after_account_change), \
                patch.object(self.widget, "send_gift") as send:
            popup.confirm()
            send.assert_not_called()

    def test_accepted_confirmation_sends_exact_captured_selection_once(self):
        popup = ui.GiftPopup(self.widget)
        self.widget.popup = popup
        gift = api.gift_catalog(catalog())[0]
        popup.set_gifts((gift,))
        popup.choose(gift)
        popup.quantity.setValue(3)
        key = self.widget.snapshot()
        with patch.object(ui.GiftConfirmDialog, "exec", return_value=ui.QDialog.Accepted), \
                patch.object(self.widget, "send_gift") as send:
            popup.confirm()
            send.assert_called_once_with(gift, 3, key)

    def test_cross_tile_send_does_not_start_second_request(self):
        self.owner.sending = True
        with patch.object(ui.Request, "start") as start:
            self.widget.start("text", Mock())
            start.assert_not_called()
        self.assertIn("已有发送请求", self.widget.edit.toolTip())

    def test_pending_send_cancelled_when_account_changes(self):
        request = SimpleNamespace(key=(self.widget.snapshot(), "gift"), cancelled=threading.Event())
        self.widget.pending = request
        self.owner.platform._playback_cookies = lambda: requests.cookies.RequestsCookieJar()
        self.widget.check_identity()
        self.assertTrue(request.cancelled.is_set())

    def test_input_method_enter_does_not_send(self):
        self.widget.edit.inputMethodEvent(QInputMethodEvent("拼", []))
        with patch.object(self.widget.edit, "returnPressed") as signal:
            self.widget.edit.keyPressEvent(QKeyEvent(QKeyEvent.KeyPress, Qt.Key_Return, Qt.NoModifier))
            signal.emit.assert_not_called()


class ReceiveTests(unittest.TestCase):
    def setUp(self):
        self.jar = cookie_jar()
        self.jar.set("acf_uid", "42", domain=".douyu.com", path="/")
        self.platform = SimpleNamespace(normalize=lambda value: "douyu:" + str(value).removeprefix("douyu:"),
            _playback_cookies=lambda: self.jar, room_info=Mock(return_value=SimpleNamespace(room_id="douyu:8888")))
        self.client = receive.DouyuDanmakuClient("9999", self.platform)
        self.events = []
        self.client.message.connect(self.events.append)
        self.receipt = api.ChatReceipt("42", "用户", "hello")

    def tearDown(self):
        self.client.stop()
        self.client.deleteLater()
        APP.processEvents()

    def broadcast(self, uid="42", text="hello"):
        self.client.receive_broadcast({"uid": uid, "txt": text, "nn": "用户"})

    def test_broadcast_preserves_uid_and_marks_only_current_user(self):
        self.broadcast()
        self.broadcast("24")
        self.assertEqual(self.events[0]["uid"], "42")
        self.assertTrue(self.events[0]["self_sent"])
        self.assertFalse(self.events[1]["self_sent"])
        self.jar.set("acf_uid", "24", domain=".douyu.com", path="/")
        with patch.object(receive.time, "monotonic", return_value=self.client._identity_deadline + .01):
            self.broadcast()
        self.assertFalse(self.events[-1]["self_sent"])

    def test_confirmed_send_visible_without_public_broadcast_and_boxed(self):
        receive.relay_for(self.platform).confirmed.emit("douyu:9999", self.receipt)
        self.assertEqual(len(self.events), 1)
        self.assertTrue(self.events[0]["self_sent"])
        self.assertEqual(self.events[0]["delivery"], "send_receipt")


    def test_confirmed_event_uses_shared_bilibili_outline_renderer(self):
        from ddm.video_danmaku import VideoDanmaku
        from ddm.danmaku_raster import CommentRaster
        self.client.receive_confirmed("douyu:9999", self.receipt)
        overlay = VideoDanmaku()
        overlay.resize(640, 360)
        overlay.enabled = overlay.active = True
        overlay.show()
        APP.processEvents()
        try:
            with patch.object(CommentRaster, "_draw_self_sent_box", wraps=CommentRaster._draw_self_sent_box) as draw:
                self.assertTrue(overlay.add_event(self.events[0]))
                deadline = time.monotonic() + 2
                while not overlay.comments and time.monotonic() < deadline:
                    QTest.qWait(10)
                draw.assert_called_once()
            self.assertTrue(overlay.comments[0].self_sent)
        finally:
            overlay.close()
            overlay.deleteLater()

    def test_receipt_then_public_broadcast_emits_once(self):
        self.client.receive_confirmed("douyu:9999", self.receipt)
        self.broadcast()
        self.assertEqual(len(self.events), 1)

    def test_public_broadcast_then_receipt_emits_once(self):
        self.broadcast()
        self.client.receive_confirmed("douyu:9999", self.receipt)
        self.assertEqual(len(self.events), 1)
        self.assertTrue(self.events[0]["self_sent"])

    def test_identical_messages_from_others_and_repeated_sends_not_lost(self):
        for _ in range(2):
            self.client.receive_confirmed("douyu:9999", self.receipt)
        self.broadcast("24")
        self.broadcast()
        self.broadcast()
        self.assertEqual(len(self.events), 3)

    def test_busy_room_does_not_evict_pending_own_receipt(self):
        self.client.receive_confirmed("douyu:9999", self.receipt)
        for number in range(400):
            self.broadcast("24", str(number))
        self.broadcast()
        self.assertEqual(len(self.events), 401)

    def test_old_match_expires_and_stop_or_other_room_cannot_echo(self):
        with patch.object(receive.time, "monotonic", return_value=0):
            self.client.receive_confirmed("douyu:9999", self.receipt)
        with patch.object(receive.time, "monotonic", return_value=31):
            self.broadcast()
        self.assertEqual(len(self.events), 2)
        self.client.receive_confirmed("douyu:123", self.receipt)
        self.client.stop()
        self.client.receive_confirmed("douyu:9999", self.receipt)
        self.broadcast()
        self.assertEqual(len(self.events), 2)

    def test_bursts_do_not_repeatedly_load_credentials_on_gui_thread(self):
        with patch.object(self.platform, "_playback_cookies", return_value=self.jar) as load:
            with patch.object(receive.time, "monotonic", return_value=100):
                for index in range(1000):
                    self.broadcast("42", str(index))
            self.assertEqual(load.call_count, 1)
            self.assertEqual(len(self.events), 1000)
            self.assertTrue(all(event["self_sent"] for event in self.events))
            self.jar.clear()
            with patch.object(receive.time, "monotonic", return_value=101.01):
                self.broadcast()
            self.assertEqual(load.call_count, 2)
            self.assertFalse(self.events[-1]["self_sent"])

    def test_real_tcp_server_requires_ping_reply_to_continue_chat(self):
        async def scenario():
            received, closed = asyncio.Event(), asyncio.Event()
            replies = []
            async def serve(reader, writer):
                buffer = bytearray()
                try:
                    while chunk := await reader.read(4096):
                        buffer.extend(chunk)
                        for event in api.douyu_messages(buffer):
                            if event.get("type") == "loginreq":
                                writer.write(api.packet({"type": "loginres"}))
                            elif event.get("type") == "joingroup":
                                writer.write(api.packet({"type": "pingreq", "tick": "first"}))
                            elif event.get("type") == "pingres":
                                replies.append(event.get("tick"))
                                writer.write(api.packet({"type": "chatmsg", "uid": "42", "txt": event["tick"]}))
                                if event["tick"] == "first":
                                    writer.write(api.packet({"type": "pingreq", "tick": "second"}))
                                else:
                                    received.set()
                        await writer.drain()
                finally:
                    writer.close()
                    try:
                        await writer.wait_closed()
                    except OSError:
                        pass
                    closed.set()
            server = await asyncio.start_server(serve, "127.0.0.1", 0)
            connect = asyncio.open_connection
            async def redirect(_host, _port):
                return await connect("127.0.0.1", server.sockets[0].getsockname()[1])
            task = None
            try:
                with patch.object(receive.asyncio, "open_connection", redirect):
                    task = asyncio.create_task(self.client._douyu())
                    await asyncio.wait_for(received.wait(), 1)
                    for _ in range(10):
                        if len(self.events) == 2:
                            break
                        await asyncio.sleep(.005)
                    self.assertEqual([event["text"] for event in self.events], ["first", "second"])
                    self.assertEqual(replies, ["first", "second"])
            finally:
                if task is not None:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                await asyncio.wait_for(closed.wait(), 1)
                server.close()
                await server.wait_closed()
        asyncio.run(scenario())

    def test_silent_socket_times_out_and_close_cannot_block_reconnect(self):
        async def scenario():
            first = True
            async def read(_size):
                nonlocal first
                if first:
                    first = False
                    return api.packet({"type": "loginres"})
                await asyncio.Future()
            async def stuck_close():
                await asyncio.Future()
            writer = SimpleNamespace(write=Mock(), drain=AsyncMock(), close=Mock(),
                wait_closed=stuck_close, transport=Mock())
            with patch.object(receive.asyncio, "open_connection", new=AsyncMock(return_value=(SimpleNamespace(read=read), writer))), \
                    patch.object(receive, "DOUYU_HEARTBEAT", .01), \
                    patch.object(receive, "DOUYU_RECEIVE_TIMEOUT", .04), \
                    patch.object(receive, "DOUYU_CLOSE_TIMEOUT", .01):
                with self.assertRaisesRegex(ValueError, "Douyu response timeout"):
                    await asyncio.wait_for(self.client._douyu(), .3)
            sent = api.douyu_messages(bytearray(b"".join(call.args[0] for call in writer.write.call_args_list)))
            self.assertGreaterEqual(sum(event.get("type") == "mrkl" for event in sent), 2)
            writer.transport.abort.assert_called_once()
        asyncio.run(scenario())

    def test_quiet_room_stays_connected_when_heartbeat_replies_continue(self):
        async def scenario():
            closed = asyncio.Event()
            heartbeats = []
            async def serve(reader, writer):
                buffer = bytearray()
                try:
                    while chunk := await reader.read(4096):
                        buffer.extend(chunk)
                        for event in api.douyu_messages(buffer):
                            if event.get("type") == "loginreq":
                                writer.write(api.packet({"type": "loginres"}))
                            elif event.get("type") == "mrkl":
                                heartbeats.append(event)
                                writer.write(api.packet({"type": "mrkl"}))
                        await writer.drain()
                finally:
                    writer.close()
                    try:
                        await writer.wait_closed()
                    except OSError:
                        pass
                    closed.set()
            server = await asyncio.start_server(serve, "127.0.0.1", 0)
            connect = asyncio.open_connection
            async def redirect(_host, _port):
                return await connect("127.0.0.1", server.sockets[0].getsockname()[1])
            task = None
            try:
                with patch.object(receive.asyncio, "open_connection", redirect), \
                        patch.object(receive, "DOUYU_HEARTBEAT", .03), \
                        patch.object(receive, "DOUYU_RECEIVE_TIMEOUT", .2):
                    task = asyncio.create_task(self.client._douyu())
                    await asyncio.sleep(.45)
                    self.assertFalse(task.done(), f"Quiet chat must stay connected: {task.exception() if task.done() else None}, replies={len(heartbeats)}")
                    self.assertGreaterEqual(len(heartbeats), 4)
                    self.assertEqual(self.events, [])
            finally:
                if task is not None:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                await asyncio.wait_for(closed.wait(), 1)
                server.close()
                await server.wait_closed()
        asyncio.run(scenario())

    def test_reconnect_reuses_resolved_real_room_without_another_http_lookup(self):
        writer = SimpleNamespace(write=Mock(), drain=AsyncMock(), close=Mock(), wait_closed=AsyncMock())
        with patch.object(receive.asyncio, "open_connection", new=AsyncMock(return_value=(SimpleNamespace(read=AsyncMock(return_value=b"")), writer))):
            for attempt in range(2):
                with self.assertRaises(OSError):
                    asyncio.run(self.client._douyu(attempt))
        self.platform.room_info.assert_called_once_with("douyu:9999")
        sent = api.douyu_messages(bytearray(b"".join(call.args[0] for call in writer.write.call_args_list)))
        self.assertTrue(all(event["roomid"] == "8888" for event in sent if event.get("type") == "loginreq"))

    def test_server_ping_is_answered_immediately_and_keeps_receiving(self):
        login = api.packet({"type": "loginres"})
        first = api.packet({"type": "pingreq", "tick": "1793118592460"})
        second = api.packet({"type": "pingreq", "tick": "next/@"})
        chat = api.packet({"type": "chatmsg", "uid": "42", "txt": "after ping", "nn": "用户"})
        chunks = iter([login + first[:8], first[8:], second, chat, b""])
        writer = SimpleNamespace(write=Mock(), drain=AsyncMock(), close=Mock(), wait_closed=AsyncMock())
        def sent():
            return api.douyu_messages(bytearray(b"".join(call.args[0] for call in writer.write.call_args_list)))
        async def read(_size):
            chunk = next(chunks)
            if chunk == second:
                self.assertTrue(any(event == {"type": "pingres", "tick": "1793118592460"} for event in sent()),
                                "Must answer ping before waiting for another read or heartbeat")
            if chunk == chat:
                self.assertTrue(any(event == {"type": "pingres", "tick": "next/@"} for event in sent()))
            return chunk
        with patch.object(receive.asyncio, "open_connection", new=AsyncMock(return_value=(SimpleNamespace(read=read), writer))):
            with self.assertRaises(OSError):
                asyncio.run(self.client._douyu())
        APP.processEvents()
        self.assertEqual([event["text"] for event in self.events], ["after ping"])
        self.assertEqual(sum(event.get("type") == "joingroup" for event in sent()), 1)
        self.assertEqual(sum(event.get("type") == "pingres" for event in sent()), 2)

    def test_split_packets_canonical_room_and_subscription_survive(self):
        packet = api.packet({"type": "loginres"}) + api.packet({"type": "chatmsg", "uid": "42", "txt": "hello", "nn": "用户"})
        reader = SimpleNamespace(read=AsyncMock(side_effect=[packet[:9], packet[9:27], packet[27:], b""]))
        writer = SimpleNamespace(write=Mock(), drain=AsyncMock(), close=Mock(), wait_closed=AsyncMock())
        with patch.object(receive.asyncio, "open_connection", new=AsyncMock(return_value=(reader, writer))):
            with self.assertRaises(OSError):
                asyncio.run(self.client._douyu())
        APP.processEvents()
        self.assertEqual(self.client.canonical_room, "douyu:8888")
        self.assertEqual(len(self.events), 1)
        self.assertTrue(self.events[0]["self_sent"])
        sent = api.douyu_messages(bytearray(b"".join(call.args[0] for call in writer.write.call_args_list)))
        self.assertTrue(any(event.get("type") == "joingroup" and event.get("rid") == "8888" for event in sent))
        writer.close.assert_called_once()


class HuyaTests(unittest.TestCase):
    def setUp(self):
        self.session = Mock(cookies=cookie_jar(), headers={})
        self.session.__enter__ = Mock(return_value=self.session)
        self.session.__exit__ = Mock(return_value=False)
        self.session.get.return_value = response({})
        self.session.get.return_value.text = 'var TT_ROOM_DATA = {"id":42,"channel":100,"sid":200};'
        self.platform = SimpleNamespace(kind="huya", normalize=lambda room: room if str(room).startswith("huya:") else "huya:"+str(room),
            room_url=lambda room: "https://www.huya.com/"+room.split(":")[-1],
            account_info=Mock(return_value={"uid":"42"}), _playback_cookies=cookie_jar)
        self.client = huya.HuyaAPI(self.platform, cookie_jar(), session_factory=lambda: self.session)
        self.real_transport=huya.send_wup
        gateway_patch=patch.object(huya,"send_wup",new=AsyncMock(side_effect=self.ack))
        self.gateway=gateway_patch.start()
        self.addCleanup(gateway_patch.stop)

    async def ack(self, body, base, user, uid, request_id, cancelled, **kwargs):
        return huya.parse_reply(self.reply(request_id), request_id)

    def reply(self, request_id=7, status=0, method="sendMessage", *, missing_status=False):
        payload = b"\x0a" + (b"" if missing_status else huya.tars_int(0,status)) + b"\x0b"
        values = b"\x08"+huya.tars_int(0,1)+huya.huya_string(0,"tRsp")+huya.tars_bytes(1,payload)
        body = huya.tars_int(1,3)+huya.tars_int(4,request_id)+huya.huya_string(5,"liveui")+huya.huya_string(6,method)+huya.tars_bytes(7,values)
        return struct.pack(">I",len(body)+4)+body

    def test_wup_send_has_explicit_success_and_correct_room_and_text(self):
        self.assertEqual(self.client.send_text("huya:lpl", " 123 "), "虎牙已确认发送")
        self.gateway.assert_called_once()
        self.session.post.assert_not_called()
        env=huya.tars_fields(self.gateway.call_args.args[0])
        self.assertEqual((env[5],env[6]),("liveui","sendMessage"))
        # Captured web bytes: tag 5 string length 6, then tag 6 (0x66).
        # The ASCII 'f' is a TARS field header, not part of the servant name.
        wire = bytes.fromhex("56 06 6c 69 76 65 75 69 66 0b 73 65 6e 64 4d 65 73 73 61 67 65")
        self.assertEqual(huya.tars_fields(wire), {5:"liveui",6:"sendMessage"})
        self.assertIn(wire,self.gateway.call_args.args[0])
        values=huya.tars_fields(env[7])[0]
        body=huya.tars_fields(dict(zip(values[::2],values[1::2]))["tReq"])[0]
        self.assertEqual((body[1],body[2],body[3],body[8]),(100,200,"123",42))
        self.assertEqual(body[0][0],42)

    def test_reply_matches_id_method_and_status(self):
        for data in [self.reply(8), self.reply(method="other"), self.reply(status=1),self.reply(missing_status=True),b"bad"]:
            with self.assertRaises(api.InteractionError):huya.parse_reply(data,7)
        self.assertEqual(huya.parse_reply(self.reply(),7),"虎牙已确认发送")

    def test_wup_rejection_includes_numeric_code_and_stage(self):
        body=huya.tars_fields(self.reply()[4:])
        values=b"\x08"+huya.tars_int(0,1)+huya.huya_string(0,"")+huya.tars_bytes(1,huya.tars_int(0,-7))
        packet=huya.tars_int(1,3)+huya.tars_int(4,7)+huya.huya_string(5,"liveui")+huya.huya_string(6,"sendMessage")+huya.tars_bytes(7,values)
        with self.assertRaisesRegex(api.InteractionError,"liveui.sendMessage.*-7"):
            huya.parse_reply(struct.pack(">I",len(packet)+4)+packet,7)

    def test_auto_starts_at_public_quality_and_manual_hdr_stays_available(self):
        platform=MANAGER.platforms["huya"]
        choices=[{"qn":1014100,"rate":14100},{"qn":1004000,"rate":4000},{"qn":1002000,"rate":2000}]
        with patch.dict(platform._qualities,{"huya:lpl":choices}):
            self.assertEqual(platform._select_quality("huya:lpl",10000,False)["rate"],4000)
            self.assertEqual(platform._select_quality("huya:lpl",1014100,False)["rate"],14100)

    def test_failed_probes_are_bounded(self):
        platform=MANAGER.platforms["huya"]
        session=SimpleNamespace(http=SimpleNamespace(headers={"User-Agent":"fixture"},close=Mock()))
        streams={str(n):SimpleNamespace(to_url=lambda n=n:f"https://fixture.msstatic.com/{n}.m3u8") for n in range(12)}
        with patch.object(platform,"_streams",return_value=(session,None,streams)),patch.object(platform,"_probe_hls",return_value="") as probe:
            with self.assertRaises(RuntimeError):platform.play_url("huya:lpl",1004000)
            self.assertEqual(probe.call_count,4)

    def test_gateway_failure_not_retried(self):
        self.gateway.side_effect=api.InteractionError("结果未确认")
        with self.assertRaises(api.InteractionError):self.client.send_text("huya:lpl","123")
        self.gateway.assert_called_once()
        self.session.post.assert_not_called()

    def test_no_http_write_fallback(self):
        self.session.post.side_effect=AssertionError("HTTP writes forbidden")
        self.assertEqual(self.client.send_text("huya:lpl","123"),"虎牙已确认发送")
        self.session.post.assert_not_called()

    def socket_send(self, frames):
        class Socket(FakeSocket):
            async def send_bytes(self, data):
                self.sent.append(huya.tars_fields(data))
        socket=Socket(frames)
        class Client:
            def __init__(self,**kwargs):pass
            async def __aenter__(self):return self
            async def __aexit__(self,*args):return False
            def ws_connect(self,url,**kwargs):
                assert url=="wss://cdnws.api.huya.com/"
                assert kwargs.get("ssl",True) is not False
                assert kwargs["origin"]=="https://www.huya.com"
                return socket
        user,base=huya.huya_user(self.session,"42")
        try:
            return asyncio.run(self.actual_send(b"body",base,user,42,7,lambda:False,client_factory=Client)),socket
        finally:self.socket=socket

    def test_websocket_auth_precedes_one_write_and_only_matching_ack_succeeds(self):
        self.actual_send=self.real_transport
        auth=huya.tars_int(0,11)+huya.tars_bytes(1,huya.tars_int(0,0))
        frame=lambda data:huya.tars_int(0,4)+huya.tars_bytes(1,data)
        result,socket=self.socket_send([frame(self.reply()),auth,frame(self.reply(8)),frame(self.reply())])
        self.assertEqual(result,"虎牙已确认发送")
        self.assertEqual([item[0] for item in socket.sent],[10,3])
        import hashlib
        command=socket.sent[1]
        packet=struct.pack(">I",8)+b"body"
        self.assertEqual(command[1],packet)
        self.assertEqual(command[6],hashlib.md5(packet).hexdigest())
        self.assertNotEqual(command[6],hashlib.md5(b"body").hexdigest())
        self.assertEqual((command[2],command[4],command[5]),(0,0,0))
        trace=command[3].split(":")
        self.assertEqual(trace[0],trace[1])
        self.assertEqual(trace[2:],["0","0"])

    def test_websocket_rejected_auth_never_writes_message(self):
        self.actual_send=self.real_transport
        auth=huya.tars_int(0,11)+huya.tars_bytes(1,huya.tars_int(0,1))
        with self.assertRaises(api.LoginRequired):self.socket_send([auth])
        self.assertEqual([item[0] for item in self.socket.sent],[10])

    def test_login_required_does_not_send(self):
        self.platform.account_info.side_effect=RuntimeError("expired")
        with self.assertRaises(api.LoginRequired):self.client.send_text("huya:lpl","123")
        self.session.post.assert_not_called()

    def test_invalid_draft_cancel_and_closed_room_do_not_send(self):
        for value in ("", " ", "x"*101):
            with self.assertRaises(api.InteractionError):self.client.send_text("huya:lpl",value)
        with self.assertRaises(api.InteractionError):self.client.send_text("huya:lpl","123",lambda: True)
        self.session.get.return_value.text='var TT_ROOM_DATA = {"id":0,"channel":0,"sid":0};'
        with self.assertRaises(api.InteractionError):self.client.send_text("huya:lpl","123")
        self.session.post.assert_not_called()

    def test_hls_failure_falls_back_to_same_quality_flv(self):
        platform=MANAGER.platforms["huya"]
        session=SimpleNamespace(http=SimpleNamespace(headers={"User-Agent":"fixture"},close=Mock()))
        hls=SimpleNamespace(to_url=lambda:"https://fixture.msstatic.com/live.m3u8",ddm_quality=10000)
        flv=SimpleNamespace(to_url=lambda:"https://fixture.msstatic.com/live.flv",ddm_quality=10000,ddm_transport="flv")
        with patch.object(platform,"_streams",return_value=(session,None,{"hls":hls,"flv":flv})), \
                patch.object(platform,"_probe_hls",side_effect=requests.HTTPError("403")), \
                patch.object(platform,"_probe_flv",return_value=True) as probe:
            result=platform.play_url("huya:lpl",10000)
            self.assertEqual(result[:3],("https://fixture.msstatic.com/live.flv",10000,"huya"))
            probe.assert_called_once()
        session.http.close.assert_called_once()

    def test_second_flv_cdn_is_tried_after_first_cdn_rejects(self):
        platform=MANAGER.platforms["huya"]
        session=SimpleNamespace(http=SimpleNamespace(headers={"User-Agent":"fixture"},close=Mock()))
        streams={str(n):SimpleNamespace(to_url=lambda n=n:f"https://hls{n}.test/live.m3u8",ddm_quality=1000000) for n in range(6)}
        for host in ("al", "tx"):
            streams[host]=SimpleNamespace(to_url=lambda host=host:f"https://{host}.test/live.flv",ddm_quality=1000000,ddm_transport="flv")
        with patch.object(platform,"_streams",return_value=(session,None,streams)), \
                patch.object(platform,"_probe_hls",return_value="") as hls, \
                patch.object(platform,"_probe_flv",side_effect=[requests.HTTPError("403"),True]) as flv:
            self.assertEqual(platform.play_url("huya:lpl",1000000)[0],"https://tx.test/live.flv")
            self.assertEqual(hls.call_count,2)
            self.assertEqual(flv.call_count,2)

    def test_working_hls_remains_preferred(self):
        platform=MANAGER.platforms["huya"]
        session=SimpleNamespace(http=SimpleNamespace(headers={"User-Agent":"fixture"},close=Mock()))
        hls=SimpleNamespace(to_url=lambda:"https://fixture.msstatic.com/live.m3u8",ddm_quality=10000)
        flv=SimpleNamespace(to_url=lambda:"https://fixture.msstatic.com/live.flv",ddm_quality=10000,ddm_transport="flv")
        with patch.object(platform,"_streams",return_value=(session,None,{"flv":flv,"hls":hls})), \
                patch.object(platform,"_probe_hls",return_value=hls.to_url()), \
                patch.object(platform,"_probe_flv") as probe:
            self.assertEqual(platform.play_url("huya:lpl",10000)[0],hls.to_url())
            probe.assert_not_called()

    def test_flv_signs_its_own_anticode_and_never_bypasses_member_tier(self):
        import json
        module=importlib.import_module("ddm_plugin_domestic_live.huya_platform")
        platform=MANAGER.platforms["huya"]
        info={"sHlsUrl":"https://fixture.msstatic.com","sHlsUrlSuffix":"m3u8","sHlsAntiCode":"fm=x&fs=y&wsTime=1", "sCdnType":"AL","sStreamName":"room",
              "sFlvUrl":"https://fixture.msstatic.com","sFlvUrlSuffix":"flv","sFlvAntiCode":"wsSecret=issued&wsTime=deadline&fm=opaque&fs=flvfs&ctype=flvtype"}
        data={"data":[{"gameStreamInfoList":[info]}],"vMultiStreamInfo":[{"iBitRate":0,"sDisplayName":"原画"}]}
        session=SimpleNamespace(http=Mock(cookies=cookie_jar()))
        session.http.get.return_value.text='var hyPlayerConfig={stream:'+json.dumps(data)+'};'
        parser=SimpleNamespace(url="https://www.huya.com/lpl",_get_stream_params=Mock(return_value={"wsSecret":"generated"}))
        stream=lambda session,url,params:SimpleNamespace(params=params,url=url)
        with patch.object(module,"Streamlink",return_value=session),patch.object(module,"Huya",return_value=parser), \
                patch.object(module,"HTTPStream",side_effect=stream),patch.object(platform,"_playback_cookies",return_value=cookie_jar()):
            _,_,streams=platform._streams("huya:lpl",10000)
            self.assertEqual(streams["al_flv_source"].params["wsSecret"],"generated")
            parser._get_stream_params.assert_called_with("opaque","flvfs","flvtype","deadline","room",0)
            self.assertEqual(parser._get_stream_params.call_count,2)
            selected={"qn":1010000,"rate":10000,"restricted":True}
            with patch.object(platform,"_select_quality",return_value=selected), \
                    patch.object(platform,"_authorize_4k",return_value=42), \
                    patch.object(platform,"_account_stream_params",return_value={"member":"signed"}):
                _,_,streams=platform._streams("huya:lpl",1010000)
                self.assertNotIn("al_flv_source",streams)

    def test_auto_quality_can_recover_to_source_but_manual_quality_is_preserved(self):
        platform=MANAGER.platforms["huya"]
        session=SimpleNamespace(http=SimpleNamespace(headers={"User-Agent":"fixture"},close=Mock()))
        failed=SimpleNamespace(to_url=lambda:"https://fixture.msstatic.com/hdr.m3u8",ddm_quality=1014100)
        source=SimpleNamespace(to_url=lambda:"https://fixture.msstatic.com/source.flv",ddm_quality=1000000,ddm_transport="flv")
        choices=[{"qn":1014100,"rate":14100},{"qn":1000000,"rate":0}]
        with patch.dict(platform._qualities,{"huya:lpl":choices}), \
                patch.object(platform,"_streams",side_effect=[(session,None,{"hls":failed}),(session,None,{"flv":source})]) as streams, \
                patch.object(platform,"_probe_hls",return_value=""),patch.object(platform,"_probe_flv",return_value=True):
            self.assertEqual(platform.play_url("huya:lpl",10000)[1],1000000)
            self.assertEqual(streams.call_count,2)
        with patch.dict(platform._qualities,{"huya:lpl":choices}), \
                patch.object(platform,"_streams",return_value=(session,None,{"hls":failed})) as streams, \
                patch.object(platform,"_probe_hls",return_value=""):
            with self.assertRaises(RuntimeError):platform.play_url("huya:lpl",1014100)
            streams.assert_called_once()

    def test_flv_probe_checks_header_and_closes_response(self):
        platform=MANAGER.platforms["huya"]
        good=b"FLV\x01\x05\x00\x00\x00\x09"
        for prefix,expected in [(good,True),(b"<html>error",False),(b"FLV",False),(b"FLV\x01\x00\x00\x00\x00\x09",False)]:
            reply=response({});reply.url="http://192.0.2.1/live.flv";reply.iter_content.return_value=iter([prefix[:2],prefix[2:]])
            with patch("requests.get",return_value=reply):
                self.assertEqual(platform._probe_flv("https://fixture.msstatic.com/a.flv",{}),reply.url if expected else "")
                reply.close.assert_called_once()

    def test_flv_handoff_keeps_probe_connection_and_prefix(self):
        from ddm.hls_proxy import take_flv_response
        platform=MANAGER.platforms["huya"]
        reply=response({})
        reply.url="http://192.0.2.1/live.flv"
        prefix=b"FLV\x01\x05\x00\x00\x00\x09"
        reply.iter_content.return_value=iter([prefix,b"remaining-video"])
        with patch("requests.get",return_value=reply):
            url,token=platform._probe_flv(reply.url,{},handoff=True)
        self.assertEqual(url,reply.url)
        reply.close.assert_not_called()
        item=take_flv_response(token)
        self.assertEqual(item[1],prefix)
        self.assertEqual(list(item[2]),[b"remaining-video"])
        self.assertIsNone(take_flv_response(token))
        item[0].close()

    def test_websocket_timeout_distinguishes_unsent_from_unconfirmed(self):
        self.actual_send=self.real_transport
        real_timeout=asyncio.timeout
        auth=huya.tars_int(0,11)+huya.tars_bytes(1,huya.tars_int(0,0))
        for frames,label,writes in [([None],"本次未发送",[10]),([auth,None],"结果未确认",[10,3])]:
            with patch.object(huya.asyncio,"timeout",side_effect=lambda _:real_timeout(.02)):
                with self.assertRaisesRegex(api.InteractionError,label):self.socket_send(frames)
            self.assertEqual([frame[0] for frame in self.socket.sent],writes)

    def test_huya_composer_enter_login_and_platform_visibility(self):
        parent=QWidget()
        owner=SimpleNamespace(platform=self.platform,context=SimpleNamespace(notify=Mock(),request_login=Mock()),sending=False,requests=set())
        widget=ui.HuyaComposer(owner,parent)
        try:
            parent.show()
            widget.set_room({"platform":"huya","room_id":"huya:lpl"})
            APP.processEvents()
            self.assertFalse(widget.isHidden())
            self.assertFalse(hasattr(widget, "gifts"))
            widget.edit.setText("123")
            with patch.object(widget,"start") as start:
                QTest.keyClick(widget.edit,Qt.Key_Return)
                start.assert_called_once()
            with patch.object(widget,"show_failure_details") as details:
                widget.feedback("WUP 代码：-7")
                owner.context.notify.call_args.kwargs["on_click"]()
                details.assert_called_once_with("WUP 代码：-7")
            widget.feedback("登录过期",login_required=True)
            owner.context.notify.call_args.kwargs["on_click"]()
            owner.context.request_login.assert_called_once_with("huya",reauthenticate=True)
            widget.completed(object(),(widget.snapshot(),"text","123",dict(widget.room)),"虎牙已确认发送")
            self.assertEqual(widget.edit.text(),"")
            widget.set_room({"platform":"douyu","room_id":"douyu:123"})
            self.assertTrue(widget.isHidden())
        finally:
            widget.shutdown();parent.close();parent.deleteLater();APP.processEvents()


class DouyinTests(unittest.TestCase):
    def test_active_receiver_is_registered_until_stop_and_reconnect_invalidates_history(self):
        from ddm.live_danmaku import LiveDanmakuClient
        platform = MANAGER.platforms['douyin']
        tracker = self.module.BroadcastReceipts()
        finish = threading.Event()
        with patch.object(platform, '_chat_delivery', tracker), patch.object(
                LiveDanmakuClient, 'run', lambda receiver: finish.wait(3)):
            client = platform.danmaku_client('douyin:123')
            client.start()
            try:
                for _ in range(100):
                    if client in tracker.receivers:
                        break
                    QTest.qWait(10)
                self.assertEqual(tracker.receivers, {client})
                self.assertIsNone(client.connection)
                client._receiver.status.emit('已连接')
                first = client.connection
                self.assertIsNotNone(first)
                client._receiver.status.emit('弹幕连接中断，准备重连…')
                self.assertIsNone(client.connection)
                client._receiver.status.emit('已连接')
                self.assertIsNot(first, client.connection)
                client.stop()
                self.assertFalse(tracker.receivers)
                self.assertIsNone(client.connection)
            finally:
                finish.set()
                client.wait()
                APP.processEvents()
                client.deleteLater()

    def test_platform_receiver_marks_own_broadcast_before_the_host_signal(self):
        from ddm.live_danmaku import LiveDanmakuClient

        platform = MANAGER.platforms['douyin']
        tracker = self.module.BroadcastReceipts()
        tracker.own_uid = '42'
        messages = [
            {'uid': '42', 'text': 'hello', 'message_id': '12345'},
            {'uid': '24', 'text': 'hello', 'message_id': '12346'},
        ]

        def receive(client):
            for message in messages:
                client.message.emit(message)

        with patch.object(platform, '_chat_delivery', tracker), patch.object(LiveDanmakuClient, 'run', receive):
            client = platform.danmaku_client('douyin:123')
            received = []
            client.message.connect(received.append)
            client.start()
            self.assertTrue(client.wait(1000))
            APP.processEvents()
            self.assertEqual(received, [dict(messages[0], self_sent=True), messages[1]])
            self.assertTrue(tracker.wait('douyin:123', '12345', lambda: False, timeout=0))
            client.deleteLater()

    def setUp(self):
        self.module=importlib.import_module("ddm_plugin_domestic_live.douyin_interaction")
        self.session=Mock(cookies=requests.cookies.RequestsCookieJar(),headers={})
        self.session.__enter__=Mock(return_value=self.session)
        self.session.__exit__=Mock(return_value=False)
        self.session.get.return_value=response({"status_code":0,"data":{"id_str":"12345"}})
        self.platform=SimpleNamespace(kind="douyin", normalize=lambda room:"douyin:123",room_url=lambda room:"https://live.douyin.com/123",
            account_info=Mock(return_value={"uid":"42","uname":"fixture"}),
            room_data=Mock(return_value={"room":{"id_str":"999999","status":2}}),
            _playback_cookies=lambda:requests.cookies.RequestsCookieJar())
        self.platform._chat_delivery=SimpleNamespace(wait=Mock(return_value=True),own_uid="",sample_count=Mock(return_value=0))
        self.client=self.module.DouyinAPI(self.platform,requests.cookies.RequestsCookieJar(),session_factory=lambda:self.session)

    def test_emoticons_insert_without_sending_and_keep_drafts_intact(self):
        emotes = importlib.import_module("ddm_plugin_domestic_live.douyin_emoticons")
        owner = SimpleNamespace(platform=self.platform, context=Mock(), sending=False, requests=set())
        parent = QWidget()
        widget = ui.DouyinComposer(owner, parent)
        widget.browser_chat = Mock()
        widget.set_room({"platform": "douyin", "room_id": "douyin:123"})

        def respond(url, done):
            done(catalog if url == emotes.CATALOG_URL else b'bad image')
        catalog = json.dumps({'emoji_list': [
            {'display_name': '[比心]', 'emoji_url': {'url_list': ['https://p3.douyinpic.com/a']}}]}).encode()
        try:
            with patch.object(emotes.EmoticonPopup, '_get', side_effect=respond), patch.object(widget, 'start') as start:
                parent.show()
                for width in (90, 175, 176, 240):
                    widget.resize(width, 26)
                    QTest.qWait(10)
                    self.assertEqual(widget.send.isVisible(), width >= 176)
                    self.assertTrue(widget.emote_button.isVisible() and widget.edit.width() > 0)
                    self.assertTrue(widget.rect().contains(widget.emote_button.geometry()))
                widget.edit.setText('开头替换结尾')
                widget.edit.setSelection(2, 2)
                QTest.mouseClick(widget.emote_button, Qt.LeftButton)
                popup = widget.emote_popup
                self.assertTrue(popup.isVisible() and widget.interaction_active())
                for _ in range(2):
                    QTest.mouseClick(popup.buttons[0], Qt.LeftButton)
                self.assertTrue(popup.isVisible())
                self.assertEqual(widget.edit.text(), '开头[比心][比心]结尾')
                self.assertEqual(widget.edit.cursorPosition(), 10)
                start.assert_not_called()
                QTest.keyClick(widget.edit, Qt.Key_Escape)
                self.assertFalse(popup.isVisible())
                widget.edit.setText('🙂' * 23 + 'a')
                widget.emote_button.click()
                popup.buttons[0].click()
                self.assertEqual(widget.edit.text(), '🙂' * 23 + 'a')
                self.assertIn('50', popup.status.text())
                widget.edit.setSelection(46, 1)
                popup.buttons[0].click()
                self.assertEqual(widget.edit.text(), '🙂' * 23 + '[比心]')
                start.assert_not_called()
                QTest.keyClick(widget.edit, Qt.Key_Return)
                start.assert_called_once()
                self.assertFalse(popup.isVisible())
                widget.pending = Mock()
                widget.update_controls()
                self.assertFalse(widget.emote_button.isEnabled())
                widget.pending = None
                widget.update_controls()
                widget.emote_button.click()
                widget.set_room({"platform": "douyin", "room_id": "douyin:321"})
                self.assertFalse(popup.isVisible())
                self.assertEqual(widget.edit.text(), '')
                widget.emote_button.click()
                widget.hide()
                self.assertFalse(popup.isVisible())
        finally:
            widget.shutdown()
            parent.close()
            parent.deleteLater()
            APP.processEvents()

    def test_emoticon_popup_follows_playback_opacity(self):
        from ddm import ui as host_ui
        from ddm.playback_material import refresh_plugin_popups

        emotes = importlib.import_module("ddm_plugin_domestic_live.douyin_emoticons")
        parent = QWidget()
        parent.settings = {}
        popup = emotes.EmoticonPopup(parent)
        try:
            parent.show()
            popup.show()
            APP.processEvents()
            for enabled, opacity, alpha in ((True, 0, 214), (True, 50, 235), (True, 100, 255), (False, 0, 255)):
                parent.settings.update(settings_glass_enabled=enabled, settings_glass_opacity=opacity)
                with patch.object(popup, 'update', wraps=popup.update) as update:
                    refresh_plugin_popups(parent)
                    update.assert_called_once_with()
                image = popup.grab().toImage()
                self.assertEqual(image.pixelColor(0, 0).alpha(), 0)
                for y in (4, image.height() // 2):
                    self.assertEqual(image.pixelColor(image.width() // 2, y).alpha(), alpha)
            parent.settings.update(settings_glass_enabled=True, settings_glass_opacity=0)
            with patch.object(host_ui, 'paint_playback_popup', None):
                image = popup.grab().toImage()
                self.assertEqual(image.pixelColor(image.width() // 2, 4).alpha(), 255)
        finally:
            popup.close()
            parent.close()
            parent.deleteLater()
            APP.processEvents()

    def test_emoticon_catalog_filters_hidden_invalid_and_untrusted_entries(self):
        emotes = importlib.import_module("ddm_plugin_domestic_live.douyin_emoticons")
        url = 'https://p3.douyinpic.com/a'
        def item(name, hide=0):
            return dict(display_name=name, hide=hide, emoji_url={'url_list': [
                'https://douyinpic.com.example.org/x', 'http://p3.douyinpic.com/x', url, url]})
        items = [None, {}, item('[比心]'), item('[比心]'), item('[隐藏]', 1), item('错误'), item('[]'),
                 {'display_name': '[空]', 'emoji_url': None}, item('[赞]')]
        self.assertEqual(emotes.catalog_entries({'emoji_list': items}), {'[比心]': [url], '[赞]': [url]})
        for invalid in (None, [], {'emoji_list': 123}, {'status_code': 1, 'emoji_list': items}):
            self.assertFalse(emotes.catalog_entries(invalid))

    def test_emoticon_retry_scroll_and_image_fallback(self):
        emotes = importlib.import_module("ddm_plugin_domestic_live.douyin_emoticons")
        owner = SimpleNamespace(platform=self.platform, context=Mock(), sending=False, requests=set())
        widget = ui.DouyinComposer(owner)
        widget.set_room({"platform": "douyin", "room_id": "douyin:123"})
        entries = [{'display_name': f'[{i}]', 'emoji_url': {'url_list': [
            f'https://p3.douyinpic.com/{i}', f'https://p9.douyinpic.com/{i}']}} for i in range(60)]
        calls = []
        def respond(url, done):
            calls.append(url)
            if url == emotes.CATALOG_URL:
                done(b'bad' if len(calls) == 1 else json.dumps({'emoji_list': entries}).encode())
            else:
                done(b'bad' if 'p3.' in url else b'P6\n1 1\n255\nabc')
        try:
            with patch.object(emotes.EmoticonPopup, '_get', side_effect=respond):
                widget.show()
                widget.emote_button.click()
                popup = widget.emote_popup
                self.assertIn('失败', popup.status.text())
                self.assertTrue(popup.refresh.isEnabled())
                popup.refresh.click()
                QTest.qWait(50)
                self.assertEqual(len(popup.buttons), len(entries))
                self.assertFalse(popup.buttons[0].icon().isNull())
                self.assertEqual(popup.emoticons['[0]'], 'https://p9.douyinpic.com/0')
                self.assertTrue(popup.buttons[-1].icon().isNull())
                bar = popup.scroll.verticalScrollBar()
                self.assertGreater(bar.maximum(), 0)
                bar.setValue(43)
                last_row = (bar.value() + popup.scroll.viewport().height() - 1) // emotes.CELL_SIZE
                self.assertFalse(popup.buttons[last_row * emotes.COLUMNS].icon().isNull())
                bar.setValue(bar.maximum())
                self.assertFalse(popup.buttons[-1].icon().isNull())
                widget.emote_button.click()
                widget.emote_button.click()
                self.assertEqual(calls.count(emotes.CATALOG_URL), 2)
                widget.shutdown()
                self.assertFalse(popup.isVisible())
        finally:
            widget.shutdown()
            widget.deleteLater()
            APP.processEvents()

    def test_emoticon_echo_keeps_matching_text_out_of_broadcasts(self):
        tracker = self.module.BroadcastReceipts()
        receiver = Mock(room_id='douyin:123')
        tracker.receivers.add(receiver)
        receipt = self.module.OfficialAcceptance('douyin:123', '123', '1', 'fixture', '前[比心][比心]后')
        tracker.echo_accepted(receipt, {'[比心]': 'https://p3.douyinpic.com/a', '[赞]': 'unused'})
        event = receiver.local_echo.emit.call_args.args[0]
        self.assertEqual(event['text'], receipt.text)
        self.assertEqual(event['emoticons'], {'[比心]': 'https://p3.douyinpic.com/a'})
        self.assertEqual(tracker.sample_count(receipt.room_id, 0), 0)

    def test_internal_room_id_single_write_and_explicit_receipt(self):
        self.assertEqual(self.client.send_text("douyin:123"," hello "),api.ChatReceipt("42","fixture","hello"))
        self.session.get.assert_called_once()
        call=self.session.get.call_args
        self.assertEqual(call.args[0],"https://live.douyin.com/webcast/room/chat/")
        self.assertEqual(call.kwargs["params"]["room_id"],"999999")
        self.assertEqual(call.kwargs["params"]["content"],"hello")
        self.assertFalse(call.kwargs["allow_redirects"])

    def test_official_web_message_id_field_acknowledges_only_success(self):
        for field in ("msg_id_str", "msg_id"):
            self.session.get.return_value=response({"status_code":0,"data":{field:"7560000000000000123"}})
            phases=[]
            self.assertEqual(self.client.send_text("douyin:123","hello",progress=phases.append),
                             api.ChatReceipt("42","fixture","hello"))
            self.assertEqual(phases[-1],"broadcast")
        self.session.get.return_value=response({"status_code":30001,"data":{"msg_id_str":"7560000000000000123"}})
        with self.assertRaises(api.InteractionError):self.client.send_text("douyin:123","hello")
        for mid in ("", "0", "not-a-message", None):
            self.session.get.return_value=response({"status_code":0,"data":{"msg_id_str":mid}})
            with self.assertRaises(api.InteractionError):self.client.send_text("douyin:123","hello")

    def test_http_acceptance_without_broadcast_is_unconfirmed_and_never_retried(self):
        self.platform._chat_delivery.wait.return_value=False
        self.platform._chat_delivery.sample_count.return_value=3
        phases=[]
        with self.assertRaisesRegex(self.module.DeliveryUnconfirmed,"广播投递未确认"):
            self.client.send_text("douyin:123","hello",progress=phases.append)
        self.assertEqual(phases[-1],"delivery_unmatched samples=3")
        self.assertEqual(self.platform._chat_delivery.sample_count.call_args.args[0],"douyin:123")
        self.session.get.assert_called_once()

    def test_unconfirmed_receipt_reports_only_numeric_self_see_flag(self):
        self.platform._chat_delivery.wait.return_value=False
        for flag in (0, 1, None, "PRIVATE", {"cookie":"PRIVATE"}):
            with self.subTest(flag=flag):
                self.session.get.reset_mock()
                self.session.get.return_value=response({"status_code":0,"data":{
                    "msg_id_str":"12345","content_self_see_status":flag}})
                with self.assertRaises(api.InteractionError) as error:
                    self.client.send_text("douyin:123","hello")
                detail=str(error.exception)
                self.assertIn("广播投递未确认",detail)
                self.assertIn("content_self_see_status",detail)
                self.assertNotIn("PRIVATE",detail)
                self.session.get.assert_called_once()

    def test_broadcast_tracker_matches_room_and_message_and_marks_own(self):
        tracker=self.module.BroadcastReceipts()
        tracker.own_uid="42"
        event={"message_id":"123", "uid":"42"}
        tracker.observe("douyin:123",event)
        self.assertTrue(event["self_sent"])
        self.assertTrue(tracker.wait("douyin:123","123",lambda:False,timeout=0))
        self.assertFalse(tracker.wait("douyin:124","123",lambda:False,timeout=0))
        self.assertFalse(tracker.wait("douyin:123","124",lambda:False,timeout=0))
        self.assertFalse(tracker.wait("douyin:123","123",lambda:True,timeout=0))

    def test_broadcast_uses_only_the_primary_id_without_changing_the_host_event(self):
        tracker = self.module.BroadcastReceipts()
        room = 'douyin:123'
        event = dict(message_id='100', common_message_id='7560000000000000123', uid='42', text='hello')
        with patch.object(self.module.time, 'monotonic', return_value=12):
            tracker.observe(room, event)
            self.assertEqual(event['common_message_id'], '7560000000000000123')
            self.assertEqual(tracker.sample_count(room, 11), 1)
            self.assertEqual(tracker.find_own(room, '42', 'hello', 11), '100')
            self.assertEqual(tracker.match_layer(room, '42', 'hello', 11, '100'), 'message_id')
            self.assertTrue(tracker.wait(room, '100', lambda: False, timeout=0))
            self.assertFalse(tracker.wait(room, '100', lambda: True, timeout=0))
            self.assertFalse(tracker.has_own_since(room, '42', 11, '100'))
            self.assertEqual(tracker.match_summary(room, '42', 'hello', 11, '100'),
                             'samples=1 idSeen=True senderTextSeen=True')
            for mid in (event['common_message_id'], '10', '101'):
                self.assertFalse(tracker.find_own(room, '42', 'hello', 11, message_id=mid))
                self.assertFalse(tracker.wait(room, mid, lambda: False, timeout=0))
                self.assertEqual(tracker.match_layer(room, '42', 'hello', 11, mid), 'none')
                self.assertTrue(tracker.has_own_since(room, '42', 11, mid))
                self.assertEqual(tracker.match_summary(room, '42', 'hello', 11, mid),
                                 'samples=1 idSeen=False senderTextSeen=True')
            for args in (('douyin:999', '42', 'hello', 11), (room, '24', 'hello', 11),
                         (room, '42', 'other', 11), (room, '42', 'hello', 13)):
                self.assertFalse(tracker.find_own(*args, message_id='100'))
                self.assertEqual(tracker.match_layer(*args, '100'), 'none')
            tracker.observe(room, dict(event, message_id='101', common_message_id='201'))
            self.assertEqual(tracker.find_own(room, '42', 'hello', 11, message_id='101'), '101')
            self.assertTrue(tracker.has_own_since(room, '42', 11, '100'))
            self.assertEqual(tracker.sample_count(room, 11), 2)

    def test_dual_id_comparison_is_read_only_and_uses_the_same_sender_room_and_time(self):
        tracker = self.module.BroadcastReceipts()
        room = 'douyin:123'
        with patch.object(self.module.time, 'monotonic', return_value=12):
            for outer, inner in [('100', '200'), ('101', '101'), ('102', 203)]:
                tracker.observe(room, dict(message_id=outer, common_message_id=inner, uid='42', text='hello'))
            for mid, expected in [('100', 'message_id'), ('200', 'common'), ('101', 'both'),
                                  ('203', 'none'), ('', 'none'), (None, 'none')]:
                self.assertEqual(tracker.dual_layer(room, '42', 'hello', 11, mid), expected)
            for args in (('douyin:999', '42', 'hello', 11), (room, '24', 'hello', 11),
                         (room, '42', 'other', 11), (room, '42', 'hello', 13)):
                self.assertEqual(tracker.dual_layer(*args, '200'), 'none')
            self.assertFalse(tracker.find_own(room, '42', 'hello', 11, message_id='200'))
            self.assertFalse(tracker.wait(room, '200', lambda: False, timeout=0))
            self.assertEqual(tracker.sample_count(room, 11), 3)

    def test_match_layer_reports_only_the_normalized_message_id(self):
        tracker = self.module.BroadcastReceipts()
        room = 'douyin:123'
        for ids in (dict(message_id='101'), dict(common_message_id='102'),
                    dict(message_id='103', common_message_id='103'), dict(message_id='invalid')):
            tracker.observe(room, dict(ids, uid='42', text='hello'))
        tracker.observe(room, dict(message_id='104', uid='24', text='hello'))
        tracker.observe(room, dict(common_message_id='104', uid='42', text='other'))
        for mid, expected in [('101', 'message_id'), ('102', 'none'), ('103', 'message_id'), ('104', 'none'),
                              ('invalid', 'none'), ('', 'none'), (None, 'none'), (101, 'none')]:
            self.assertEqual(tracker.match_layer(room, '42', 'hello', 0, mid), expected)
        self.assertEqual(tracker.sample_count(room, 0), 4)
        self.assertFalse(tracker.wait(room, '', lambda: False, timeout=0))
        self.assertIn('idSeen=False', tracker.match_summary(room, '42', 'hello', 0, ''))

    def test_delivery_samples_exclude_other_rooms_old_and_missing_ids(self):
        tracker=self.module.BroadcastReceipts()
        with patch.object(self.module.time,"monotonic",return_value=10):
            tracker.observe("douyin:123",{"message_id":"old"})
        with patch.object(self.module.time,"monotonic",return_value=12):
            tracker.observe("douyin:123",{"txt":"PRIVATE"})
            tracker.observe("douyin:124",{"message_id":"other"})
            tracker.observe("douyin:123",{"message_id":"new"})
        self.assertEqual(tracker.sample_count("douyin:123",11),1)
        self.assertFalse(tracker.wait("douyin:123","missing",lambda:False,timeout=0))
        for i in range(520):
            tracker.observe("douyin:123",{"message_id":str(i)})
        self.assertEqual(tracker.sample_count("douyin:123",0),512)

    def test_common_only_is_ignored_until_host_supplies_the_primary_id(self):
        tracker = self.module.BroadcastReceipts()
        for mid in (None, 123, '0', '-1', 'abc', '1' * 21, '123'):
            tracker.observe('douyin:123', dict(common_message_id=mid, uid='42', text='hello'))
        self.assertEqual(tracker.sample_count('douyin:123', 0), 0)
        tracker.observe('douyin:123', dict(message_id='123', common_message_id='123', uid='42', text='hello'))
        self.assertEqual(tracker.sample_count('douyin:123', 0), 1)
        self.assertEqual(tracker.find_own('douyin:123', '42', 'hello', 0), '123')

    def test_review_observer_requires_new_own_broadcast_and_excludes_original_receipt(self):
        tracker=self.module.BroadcastReceipts()
        with patch.object(self.module.time,"monotonic",return_value=10):
            tracker.observe("douyin:123",{"message_id":"old","uid":"42"})
        with patch.object(self.module.time,"monotonic",return_value=12):
            tracker.observe("douyin:123",{"message_id":"original","uid":"42"})
            tracker.observe("douyin:123",{"message_id":"other","uid":"24"})
            tracker.observe("douyin:124",{"message_id":"other-room","uid":"42"})
            tracker.observe("douyin:123",{"message_id":"no-user"})
        self.assertFalse(tracker.has_own_since("douyin:123","42",11,"original"))
        tracker.observe("douyin:123",{"message_id":"new","uid":"42"})
        self.assertTrue(tracker.has_own_since("douyin:123","42",11,"original"))
        self.assertFalse(tracker.has_own_since("douyin:123","",11,"original"))

    def test_browser_transport_writes_once_and_has_no_http_fallback(self):
        transport=Mock(return_value={"status_code":0,"data":{"msg_id_str":"12345"}})
        self.client.transport=transport
        self.assertEqual(self.client.send_text("douyin:123","hello"),api.ChatReceipt("42","fixture","hello"))
        transport.assert_called_once()
        self.session.get.assert_not_called()
        self.assertEqual(transport.call_args.args[1]["room_id"],"999999")
        self.assertEqual(transport.call_args.args[1]["_sender_uid"],"42")
        transport.side_effect=api.InteractionError("official client failed")
        with self.assertRaises(api.InteractionError):self.client.send_text("douyin:123","hello")
        self.assertEqual(transport.call_count,2)
        self.session.get.assert_not_called()

    def test_browser_specific_failure_is_not_masked_as_http_failure(self):
        self.client.transport=Mock(side_effect=api.InteractionError("官网发送模块未就绪"))
        with self.assertRaisesRegex(api.InteractionError,"官网发送模块未就绪"):
            self.client.send_text("douyin:123","hello")
        self.session.get.assert_not_called()

    def test_official_acceptance_is_not_a_local_broadcast(self):
        self.client.transport = Mock(return_value={'accepted_id': '123'})
        phases = []
        result = self.client.send_text('douyin:123', 'hello', progress=phases.append)
        self.assertIsInstance(result, self.module.OfficialAcceptance)
        self.assertNotIsInstance(result, api.ChatReceipt)
        self.assertNotIn('broadcast', phases)
        self.client.transport.assert_called_once()
        self.session.get.assert_not_called()

    def test_official_acceptance_requires_browser_and_valid_message_id(self):
        invalid = [{'accepted_id': mid} for mid in (None, '', '0', 123, 'abc', '1' * 21)]
        for payload in [{}] + invalid:
            with self.subTest(payload=payload):
                self.client.transport = Mock(return_value=payload)
                with self.assertRaises(api.InteractionError):
                    self.client.send_text('douyin:123', 'hello')
                self.client.transport.assert_called_once()
        self.session.get.assert_not_called()
        self.client.transport = None
        self.session.get.return_value = response({'accepted_id': '123'})
        with self.assertRaises(api.InteractionError):
            self.client.send_text('douyin:123', 'hello')
        self.session.get.assert_called_once()

    def test_native_transport_uses_real_broadcast_without_fabricated_http_ack(self):
        tracker=self.module.BroadcastReceipts()
        self.platform._chat_delivery=tracker
        def transport(room,params,cancelled):
            tracker.observe(room,{"message_id":"12345","uid":"42","text":"hello"})
            return {"broadcast_id":"12345"}
        self.client.transport=Mock(side_effect=transport)
        phases=[]
        self.assertEqual(self.client.send_text("douyin:123","hello",progress=phases.append),api.ChatReceipt("42","fixture","hello"))
        self.assertEqual(phases[-1],"broadcast")
        self.assertNotIn("ack",phases)
        self.session.get.assert_not_called()

    def test_native_transport_cannot_claim_a_broadcast_that_was_not_received(self):
        self.platform._chat_delivery=self.module.BroadcastReceipts()
        self.client.transport=Mock(return_value={"broadcast_id":"12345"})
        with self.assertRaises(self.module.DeliveryUnconfirmed):self.client.send_text("douyin:123","hello")
        self.client.transport.assert_called_once()
        self.session.get.assert_not_called()

    def test_native_match_requires_room_user_text_and_new_receipt(self):
        tracker=self.module.BroadcastReceipts()
        with patch.object(self.module.time,"monotonic",return_value=10):
            tracker.observe("douyin:123",{"message_id":"old","uid":"42","text":"hello"})
        tracker.observe("douyin:124",{"message_id":"room","uid":"42","text":"hello"})
        tracker.observe("douyin:123",{"message_id":"user","uid":"24","text":"hello"})
        tracker.observe("douyin:123",{"message_id":"text","uid":"42","text":"other"})
        self.assertEqual(tracker.find_own("douyin:123","42","hello",11),"")
        tracker.observe("douyin:123",{"message_id":"new","uid":"42","text":"hello"})
        self.assertEqual(tracker.find_own("douyin:123","42","hello",11),"new")

    def test_details_dialog_is_selectable_and_has_separate_normal_size_buttons(self):
        dialog=ui.SendDetailsDialog({"platform":"douyin","uname":"fixture"},"阶段：官方客户端；官网发送模块未就绪")
        try:
            dialog.show();APP.processEvents()
            self.assertTrue(dialog.message_label.textInteractionFlags() & Qt.TextSelectableByMouse)
            self.assertGreaterEqual(dialog.close_button.height(),34)
            self.assertLess(dialog.close_button.width(),dialog.width()/2)
            dialog.copy_button.click()
            self.assertEqual(APP.clipboard().text(),dialog.message_label.text())
        finally:dialog.close();dialog.deleteLater();APP.processEvents()

    def test_cancelled_browser_error_does_not_suggest_login(self):
        module=importlib.import_module("ddm_plugin_domestic_live.douyin_browser")
        parent=QWidget()
        bridge=module.BrowserChat(self.platform,SimpleNamespace(window=None),parent)
        bridge.closed=True
        try:
            with self.assertRaises(api.InteractionError) as error:
                bridge.request("douyin:123",{"room_id":"999999","content":"hello"},lambda:True)
            self.assertIn("取消",str(error.exception))
            self.assertNotIn("登录",str(error.exception))
        finally:parent.deleteLater();APP.processEvents()

    def test_browser_stale_finish_cannot_close_current_request(self):
        from PySide6.QtWidgets import QDialog
        browser_module=importlib.import_module("ddm_plugin_domestic_live.douyin_browser")
        parent=QWidget()
        page=Mock()
        dialog=QDialog(parent)
        dialog.browser=SimpleNamespace(page=lambda:page)
        cancelled=lambda:False
        bridge=browser_module.BrowserChat(self.platform,SimpleNamespace(window=None),parent)
        bridge.active=dialog
        bridge._active_request={"cancelled":cancelled}
        try:
            dialog.show();APP.processEvents()
            bridge.finish(lambda:False,delivery_unconfirmed=True)
            self.assertTrue(dialog.isVisible())
            page.runJavaScript.assert_not_called()
            bridge.finish(cancelled)
            self.assertFalse(dialog.isVisible())
            page.runJavaScript.assert_called_once_with('window.__ddmChatCancelled=true')
        finally:bridge.shutdown();parent.close();parent.deleteLater();APP.processEvents()

    def test_unconfirmed_or_rejected_response_never_succeeds(self):
        for payload in [{"status_code":0,"data":{}},{"status_code":30001,"data":{}},{"data":{"id":"1"}},{"status_code":False,"data":{"id":"1"}}]:
            self.session.get.return_value=response(payload)
            with self.assertRaises(api.InteractionError):self.client.send_text("douyin:123","hello")
        self.assertEqual(self.session.get.call_count,4)

    def test_timeout_does_not_retry_or_expose_draft(self):
        self.session.get.side_effect=requests.Timeout("secret-url?content=private")
        with self.assertRaises(api.InteractionError) as error:self.client.send_text("douyin:123","private")
        self.assertNotIn("private",str(error.exception))
        self.session.get.assert_called_once()

    def test_cancel_and_offline_never_write(self):
        with self.assertRaises(api.InteractionError):self.client.send_text("douyin:123","hello",lambda:True)
        self.platform.room_data.return_value={"room":{"id_str":"999999","status":4}}
        with self.assertRaises(api.InteractionError):self.client.send_text("douyin:123","hello")
        self.session.get.assert_not_called()

    def test_account_empty_json_or_network_failure_never_submits_or_reports_expiry(self):
        for error in [requests.exceptions.JSONDecodeError("empty","",0), requests.Timeout("private-url")]:
            self.platform.account_info.side_effect=error
            stages=[]
            with self.assertRaises(api.InteractionError) as caught:
                self.client.send_text("douyin:123","hello",progress=stages.append)
            self.assertEqual(stages,['account','account_check_failed'])
            self.assertNotIsInstance(caught.exception,api.LoginRequired)
            self.assertIn("账号确认",str(caught.exception))
            self.assertIn("未提交弹幕",str(caught.exception))
            self.assertNotIn("private",str(caught.exception))
        self.session.get.assert_not_called()

    def test_account_probe_uses_complete_browser_user_agent(self):
        platform=MANAGER.platforms["douyin"]
        session=Mock()
        session.get.return_value=response({"status_code":0,"user":{"uid":"42"}})
        platform.account_info(session,lambda:False)
        ua=session.get.call_args.kwargs["headers"]["User-Agent"]
        self.assertIn("AppleWebKit",ua)
        self.assertIn("Chrome/",ua)

    def test_generic_worker_error_names_douyin(self):
        request=ui.Request((None,"text","draft",{"platform":"douyin"}),lambda *_:(_ for _ in ()).throw(requests.Timeout()))
        results=[]
        request.result.connect(lambda *args:results.append(args[-1]))
        request.run()
        self.assertIn("抖音",str(results[0]))
        self.assertNotIn("斗鱼",str(results[0]))

    def test_login_failure_never_write(self):
        self.platform.account_info.side_effect=RuntimeError("expired")
        stages=[]
        with self.assertRaises(api.LoginRequired):self.client.send_text("douyin:123","hello",progress=stages.append)
        self.assertEqual(stages,['account','account_login_required'])
        self.session.get.assert_not_called()

    def test_only_left_click_preloads_empty_douyin_editor_and_blur_releases_it(self):
        owner = SimpleNamespace(platform=self.platform, context=SimpleNamespace(notify=Mock(), log=Mock()),
                                sending=False, requests=set())
        widget = ui.DouyinComposer(owner)
        try:
            widget.set_room(dict(platform='douyin', room_id='douyin:123'))
            widget.resize(320, 26)
            widget.show()
            bridge = widget.browser_chat = Mock()
            bridge.preload.return_value = True
            widget.edit.setFocus(Qt.OtherFocusReason)
            APP.processEvents()
            self.assertTrue(widget.edit.hasFocus())
            QTest.mouseClick(widget.edit, Qt.RightButton)
            APP.processEvents()
            bridge.preload.assert_not_called()
            widget.edit.clearFocus()
            APP.processEvents()
            bridge.discard_idle.reset_mock()
            QTest.mouseClick(widget.edit, Qt.LeftButton)
            APP.processEvents()
            bridge.preload.assert_called_once_with('douyin:123')
            self.assertTrue(widget.edit.hasFocus())
            self.assertFalse(widget.edit.text() or widget.pending or widget.send.isEnabled())
            owner.context.log.assert_called_once_with('[douyin互动] 阶段=preload_click')
            widget.edit.clearFocus()
            APP.processEvents()
            bridge.discard_idle.assert_called_once_with()
            bridge.preload.reset_mock()
            QTest.mouseClick(widget.edit, Qt.LeftButton)
            widget.edit.clearFocus()
            APP.processEvents()
            bridge.preload.assert_not_called()
            QTest.mouseClick(widget.edit, Qt.LeftButton)
            APP.processEvents()
            QTest.keyClicks(widget.edit, 'draft')
            bridge.discard_idle.reset_mock()
            widget.edit.clearFocus()
            APP.processEvents()
            bridge.discard_idle.assert_not_called()
            self.assertEqual(widget.edit.text(), 'draft')
            bridge.request.assert_not_called()
            self.platform.account_info.assert_not_called()
            self.platform.room_data.assert_not_called()
            owner.context.notify.assert_not_called()
        finally:
            widget.shutdown()
            widget.close()
            widget.deleteLater()
            APP.processEvents()

    def test_only_transient_preflight_can_retain_unused_page_for_manual_retry(self):
        owner = SimpleNamespace(platform=self.platform, context=SimpleNamespace(notify=Mock(), log=Mock()),
                                sending=False, requests=set())
        widget = ui.DouyinComposer(owner)
        try:
            widget.set_room(dict(platform='douyin', room_id='douyin:123'))
            bridge = widget.browser_chat = Mock()
            bridge.preload.return_value = True
            QTest.keyClicks(widget.edit, 'draft')
            APP.processEvents()
            blocked = requests.Response()
            blocked.status_code = 403
            for error, unused, keep in [(requests.Timeout(), True, True), (requests.ConnectionError(), True, True),
                                        (requests.Timeout(), False, False), (RuntimeError(), True, False),
                                        (requests.HTTPError(response=blocked), True, False)]:
                bridge.has_unused_preload.return_value = unused
                self.platform.account_info.side_effect = error
                with self.assertRaises(api.InteractionError) as caught:
                    self.client.send_text('douyin:123', 'draft')
                request = ui.Request((widget.snapshot(), 'text', 'draft', dict(widget.room)), Mock())
                widget.pending = request
                bridge.discard_idle.reset_mock()
                widget.completed(request, request.key, caught.exception)
                APP.processEvents()
                self.assertEqual(bridge.discard_idle.call_count, int(not keep))
                self.assertEqual(widget.edit.text(), 'draft')
                self.assertTrue(widget.send.isEnabled())
                request.deleteLater()
            bridge.preload.assert_called_once()
            bridge.request.assert_not_called()
            self.session.get.assert_not_called()
        finally:
            widget.shutdown()
            widget.deleteLater()
            APP.processEvents()

    def test_user_typing_preloads_only_room_and_discards_on_clear_switch_or_shutdown(self):
        owner = SimpleNamespace(platform=self.platform, context=SimpleNamespace(notify=Mock(), log=Mock()),
                                sending=False, requests=set())
        widget = ui.DouyinComposer(owner)
        browser = importlib.import_module("ddm_plugin_domestic_live.douyin_browser")
        try:
            with patch.object(browser, 'BrowserChat') as factory, patch.object(widget, 'start') as start:
                bridge = factory.return_value
                bridge.preload.side_effect = [True, None, True]
                room = dict(platform='douyin', room_id='douyin:uid_7')
                widget.set_room(room)
                widget.edit.setText('restored')
                APP.processEvents()
                factory.assert_not_called()
                widget.edit.clear()
                QTest.keyClick(widget.edit, Qt.Key_Space)
                APP.processEvents()
                factory.assert_not_called()
                QTest.keyClicks(widget.edit, 'hello')
                APP.processEvents()
                factory.assert_called_once_with(self.platform, owner.context, widget)
                bridge.preload.assert_called_once_with('douyin:uid_7')
                bridge.request.assert_not_called()
                start.assert_not_called()
                self.platform.account_info.assert_not_called()
                self.platform.room_data.assert_not_called()
                QTest.keyClicks(widget.edit, 'burst')
                APP.processEvents()
                bridge.preload.assert_called_once_with('douyin:uid_7')
                QTest.qWait(420)
                self.assertEqual(bridge.preload.call_count, 2)
                owner.context.log.assert_called_once_with('[douyin互动] 阶段=preload_typing')
                bridge.preload.reset_mock()
                widget.edit.selectAll()
                QTest.keyClick(widget.edit, Qt.Key_Backspace)
                bridge.discard_idle.assert_called_once_with()
                QTest.keyClicks(widget.edit, 'new')
                APP.processEvents()
                bridge.preload.assert_called_once_with('douyin:uid_7')
                widget.set_room(dict(room, room_id='douyin:123'))
                self.assertEqual(bridge.discard_idle.call_count, 2)
                QTest.keyClicks(widget.edit, 'another')
                widget.shutdown()
                APP.processEvents()
                bridge.preload.assert_called_once_with('douyin:uid_7')
                bridge.shutdown.assert_called_once_with()
                owner.context.notify.assert_not_called()
        finally:
            widget.deleteLater()
            APP.processEvents()

    def test_fast_enter_and_explicit_retry_preload_the_same_edited_draft_during_account_lookup(self):
        owner = SimpleNamespace(platform=self.platform, context=SimpleNamespace(notify=Mock(), log=Mock()),
                                sending=False, requests=set())
        widget = ui.DouyinComposer(owner)
        try:
            widget.set_room(dict(platform='douyin', room_id='douyin:uid_7'))
            bridge = widget.browser_chat = Mock()
            order = []
            def preload(room):
                order.append('preload')
                return True
            bridge.preload.side_effect = preload
            with patch.object(ui.Request, 'start', side_effect=lambda: order.append('worker')):
                QTest.keyClicks(widget.edit, 'draft')
                QTest.keyClick(widget.edit, Qt.Key_Return)
                APP.processEvents()
                self.assertEqual(order, ['worker', 'preload'])
                self.assertTrue(widget.edit.isModified())
                bridge.preload.assert_called_once_with('douyin:uid_7')
                owner.context.log.assert_called_once_with('[douyin互动] 阶段=preload_send')
                widget.send_text()
                self.assertEqual(order, ['worker', 'preload'])
                request = widget.pending
                widget.completed(request, request.key, api.InteractionError('account failed'))
                APP.processEvents()
                bridge.discard_idle.assert_called_once_with()
                self.assertEqual(widget.edit.text(), 'draft')
                self.assertTrue(widget.edit.isModified())
                self.assertEqual(order, ['worker', 'preload'])
                widget.send.click()
                widget._preload(request)  # Late work from the failed send.
                widget.pending.cancelled.set()
                widget._preload(widget.pending)
                self.assertEqual(order, ['worker', 'preload', 'worker', 'preload'])
                bridge.request.assert_not_called()
                request = widget.pending
                widget.completed(request, request.key, api.InteractionError('cancelled'))
                bridge.discard_idle.reset_mock()
                widget.edit.setFocus()
                APP.processEvents()
                self.assertTrue(widget.edit.hasFocus())
                widget.send.click()
                request = widget.pending
                widget.completed(request, request.key, api.ChatReceipt('42', 'fixture', 'draft'))
                self.assertFalse(widget.edit.text())
                widget.edit.clearFocus()
                APP.processEvents()
                bridge.discard_idle.assert_called_once_with()
        finally:
            widget.shutdown()
            for request in owner.requests:
                request.deleteLater()
            widget.deleteLater()
            APP.processEvents()

    def test_restored_or_busy_draft_never_opens_a_preload_page_on_send(self):
        owner = SimpleNamespace(platform=self.platform, context=SimpleNamespace(notify=Mock()),
                                sending=True, requests=set())
        widget = ui.DouyinComposer(owner)
        try:
            widget.set_room(dict(platform='douyin', room_id='douyin:123'))
            bridge = widget.browser_chat = Mock()
            with patch.object(ui.Request, 'start') as start:
                QTest.keyClicks(widget.edit, 'busy')
                APP.processEvents()
                widget.send.click()
                start.assert_not_called()
                bridge.preload.assert_not_called()
                owner.sending = False
                widget.edit.setText('restored')
                widget.send.click()
                start.assert_called_once()
                bridge.preload.assert_not_called()
        finally:
            widget.shutdown()
            for request in owner.requests:
                request.deleteLater()
            widget.deleteLater()
            APP.processEvents()

    def test_optional_preload_failure_does_not_block_explicit_send_or_expose_draft(self):
        owner = SimpleNamespace(platform=self.platform, context=SimpleNamespace(notify=Mock(), log=Mock()),
                                sending=False, requests=set())
        widget = ui.DouyinComposer(owner)
        browser = importlib.import_module("ddm_plugin_domestic_live.douyin_browser")
        try:
            widget.set_room(dict(platform='douyin', room_id='douyin:123'))
            with patch.object(browser, 'BrowserChat') as factory, patch.object(ui.Request, 'start') as start:
                bridge = factory.return_value
                bridge.preload.side_effect = RuntimeError('PRIVATE')
                QTest.keyClicks(widget.edit, 'draft')
                APP.processEvents()
                bridge.preload.assert_called_once_with('douyin:123')
                bridge.discard_idle.assert_called_once_with()
                bridge.request.assert_not_called()
                owner.context.notify.assert_not_called()
                self.assertNotIn('PRIVATE', str(owner.context.log.mock_calls))
                self.assertEqual(widget.edit.text(), 'draft')
                QTest.keyClicks(widget.edit, 'more')
                QTest.keyClick(widget.edit, Qt.Key_Return)
                APP.processEvents()
                start.assert_called_once()
                self.assertEqual(bridge.preload.call_count, 2)
                self.assertIsNotNone(widget.pending)
                self.assertNotIn('PRIVATE', str(owner.context.log.mock_calls))
        finally:
            widget.shutdown()
            for request in owner.requests:
                request.deleteLater()
            widget.deleteLater()
            APP.processEvents()

    def test_composer_enter_visibility_and_login_action(self):
        parent=QWidget()
        owner=SimpleNamespace(platform=self.platform,context=SimpleNamespace(notify=Mock(),request_login=Mock()),sending=False,requests=set())
        widget=ui.DouyinComposer(owner,parent)
        try:
            widget.set_room({"platform":"douyin","room_id":"douyin:123"})
            self.assertFalse(widget.isHidden())
            self.assertFalse(hasattr(widget, "gifts"))
            widget.edit.setText("hello")
            request = ui.Request((widget.snapshot(), 'text', 'hello', dict(widget.room)), Mock())
            widget.pending = request
            widget.progress(request, 'prepare_web')
            self.assertEqual(widget.send.text(), '加载')
            self.assertIn('加载抖音官网', widget.edit.toolTip())
            widget.progress(request, 'wait_web_broadcast')
            self.assertEqual(widget.send.text(), '等待')
            self.assertIn('等待弹幕广播', widget.edit.toolTip())
            widget.pending = None
            request.deleteLater()
            with patch.object(widget,"start") as start:
                QTest.keyClick(widget.edit,Qt.Key_Return)
                start.assert_called_once()
            widget.feedback("expired",login_required=True)
            owner.context.notify.call_args.kwargs["on_click"]()
            owner.context.request_login.assert_called_once_with("douyin",reauthenticate=True)
            widget.set_room({"platform":"huya","room_id":"huya:1"})
            self.assertTrue(widget.isHidden())
        finally:widget.shutdown();parent.close();parent.deleteLater();APP.processEvents()

    def test_official_acceptance_releases_composer_and_only_echoes_to_matching_receivers(self):
        self.client.transport = Mock(return_value={'accepted_id': '7560000000000000123'})
        tracker = self.platform._chat_delivery = self.module.BroadcastReceipts()
        platform = MANAGER.platforms['douyin']
        with patch.object(platform, '_chat_delivery', tracker), patch.object(platform, '_anchor_uids', {'douyin:123': '7'}):
            client = platform.danmaku_client('douyin:uid_7')
            other = platform.danmaku_client('douyin:456')
        tracker.receivers.update((client, other))
        echoes, broadcasts, unrelated = [], [], []
        client.local_echo.connect(echoes.append)
        client.message.connect(broadcasts.append)
        other.local_echo.connect(unrelated.append)
        parent = QWidget()
        owner = SimpleNamespace(platform=self.platform, context=SimpleNamespace(notify=Mock()),
                                sending=False, requests=set())
        widget = ui.DouyinComposer(owner, parent)
        widget.chat_relay = Mock()
        try:
            widget.set_room({'platform': 'douyin', 'room_id': 'douyin:uid_7'})
            for edited in ('original', 'new draft'):
                echoes.clear()
                owner.context.notify.reset_mock()
                widget.edit.setText('original')
                info = (widget.snapshot(), 'text', 'original', dict(widget.room))
                request = ui.Request(info, Mock())
                widget.pending, owner.sending = request, True
                widget.update_controls()
                widget.progress(request, 'wait_web_broadcast')
                self.assertTrue(widget.edit.toolTip())
                widget.edit.setText(edited)
                accepted = self.client.send_text('douyin:uid_7', ' original ')
                widget.completed(request, info, accepted)
                self.assertEqual(echoes, [dict(kind='danmaku', self_sent=True, delivery='send_receipt',
                                               message_id='7560000000000000123', uid='42',
                                               uname='fixture', text='original')])
                self.assertFalse(broadcasts or unrelated)
                self.assertEqual(tracker.sample_count('douyin:123', 0), 0)
                owner.context.notify.assert_not_called()
                self.assertEqual(widget.edit.toolTip(), '')
                self.assertIsNone(widget._site_review)
                widget.chat_relay.confirmed.emit.assert_not_called()
                self.assertIsNone(widget.pending)
                self.assertFalse(owner.sending or widget.edit.isReadOnly())
                self.assertEqual(widget.edit.text(), '' if edited == 'original' else edited)
                self.assertEqual(widget.send.text(), '发送')
                widget.edit.setText('next')
                self.assertTrue(widget.send.isEnabled())
                with patch.object(widget, 'start') as start:
                    widget.send.click()
                    start.assert_called_once()
                request.deleteLater()
        finally:
            client.deleteLater()
            other.deleteLater()
            widget.shutdown()
            parent.deleteLater()
            APP.processEvents()

    def test_only_active_same_account_official_acceptance_can_echo(self):
        receiver = Mock(room_id='douyin:123')
        tracker = self.platform._chat_delivery = self.module.BroadcastReceipts()
        tracker.receivers.add(receiver)
        owner = SimpleNamespace(platform=self.platform, context=SimpleNamespace(notify=Mock()),
                                sending=False, requests=set())
        widget = ui.DouyinComposer(owner)
        try:
            widget.set_room({'platform': 'douyin', 'room_id': 'douyin:123'})
            widget.browser_chat = Mock()
            self.client.transport = Mock(return_value={'accepted_id': '123'})
            accepted = self.client.send_text('douyin:123', 'hello')
            for case, value in [('rejected', self.module.DeliveryUnconfirmed('HTTP 403')),
                                ('broadcast', api.ChatReceipt('42', 'fixture', 'hello')),
                                ('identity', accepted), ('cancelled', accepted), ('stopped', accepted)]:
                widget.edit.setText('hello')
                key = widget.snapshot() if case != 'identity' else ('douyin:123', ('changed',))
                info = (key, 'text', 'hello', dict(widget.room))
                request = ui.Request(info, Mock())
                widget.pending = request
                if case == 'cancelled':
                    request.cancelled.set()
                if case == 'stopped':
                    tracker.receivers.discard(receiver)
                owner.context.notify.reset_mock()
                widget.browser_chat.discard_idle.reset_mock()
                widget.completed(request, info, value)
                receiver.local_echo.emit.assert_not_called()
                if case in ('identity', 'rejected'):
                    owner.context.notify.assert_called_once()
                else:
                    owner.context.notify.assert_not_called()
                if case in ('identity', 'rejected', 'cancelled'):
                    widget.browser_chat.discard_idle.assert_called_once_with()
                    self.assertEqual(widget.edit.text(), 'hello')
                else:
                    widget.browser_chat.discard_idle.assert_not_called()
                    self.assertEqual(widget.edit.text(), '')
                request.deleteLater()
        finally:
            widget.shutdown()
            widget.deleteLater()
            APP.processEvents()

    def test_official_acceptance_after_leaving_and_returning_keeps_new_identical_draft(self):
        self.client.transport = Mock(return_value={'accepted_id': '123'})
        receiver = Mock(room_id='douyin:123')
        self.platform._chat_delivery = self.module.BroadcastReceipts()
        self.platform._chat_delivery.receivers.add(receiver)
        owner = SimpleNamespace(platform=self.platform, context=SimpleNamespace(notify=Mock()),
                                sending=True, requests=set())
        widget = ui.DouyinComposer(owner)
        try:
            room = {'platform': 'douyin', 'room_id': 'douyin:123'}
            widget.set_room(room)
            widget.edit.setText('same')
            info = (widget.snapshot(), 'text', 'same', room)
            request = ui.Request(info, Mock())
            widget.pending = request
            widget.set_room(dict(room, room_id='douyin:456'))
            widget.set_room(room)
            widget.edit.setText('same')
            widget.completed(request, info, self.client.send_text('douyin:123', 'same'))
            receiver.local_echo.emit.assert_not_called()
            self.assertEqual(widget.edit.text(), 'same')
            self.assertTrue(widget.send.isEnabled())
            self.assertFalse(owner.sending)
            owner.context.notify.assert_not_called()
            request.deleteLater()
        finally:
            widget.shutdown()
            widget.deleteLater()
            APP.processEvents()

    def test_site_confirmation_only_clears_the_matching_retained_draft(self):
        parent = QWidget()
        owner = SimpleNamespace(platform=self.platform, context=SimpleNamespace(notify=Mock()),
                                sending=False, requests=set())
        widget = ui.DouyinComposer(owner, parent)
        room = {'platform': 'douyin', 'room_id': 'douyin:123'}
        try:
            widget.set_room(room)
            for edited in ('original', 'new draft'):
                widget.edit.setText('original')
                info = (widget.snapshot(), 'text', 'original', room)
                request = ui.Request(info, Mock())
                widget.pending = request
                widget.completed(request, info, self.module.DeliveryUnconfirmed('pending review'))
                widget.edit.setText(edited)
                owner.context.notify.reset_mock()
                widget._confirm_seen_on_site(threading.Event().is_set)
                self.assertEqual(widget.edit.text(), edited)
                owner.context.notify.assert_not_called()
                widget._confirm_seen_on_site(request.cancelled.is_set)
                self.assertEqual(widget.edit.text(), '' if edited == 'original' else edited)
                owner.context.notify.assert_called_once()
                notice = owner.context.notify.call_args.args[0]
                self.assertIn('官网看到这条弹幕', notice)
                self.assertIn('尚未确认收到直播间广播', notice)
                request.deleteLater()
        finally:
            widget.shutdown()
            parent.deleteLater()
            APP.processEvents()

    def test_composer_releases_official_page_after_delivery_success_or_error(self):
        parent=QWidget()
        owner=SimpleNamespace(platform=self.platform,context=SimpleNamespace(notify=Mock(),request_login=Mock()),sending=False,requests=set())
        widget=ui.DouyinComposer(owner,parent)
        widget.browser_chat=SimpleNamespace(request=Mock(),finish=Mock(),shutdown=Mock())
        cancelled, progress=Mock(return_value=False),Mock()
        try:
            widget.set_room({'platform':'douyin','room_id':'douyin:123'})
            widget.edit.setText('hello')
            for failure in (None,api.InteractionError('other failure'),self.module.DeliveryUnconfirmed('broadcast unconfirmed')):
                with self.subTest(failure=failure), patch.object(widget,'start') as start, \
                        patch.object(self.module,'DouyinAPI') as client:
                    client.return_value.send_text.side_effect=failure
                    widget.browser_chat.finish.reset_mock()
                    widget.send_text()
                    operation=start.call_args.args[1]
                    if failure:
                        with self.assertRaises(api.InteractionError):operation(cancelled,progress)
                    else:operation(cancelled,progress)
                    widget.browser_chat.finish.assert_called_once_with(cancelled,
                        delivery_unconfirmed=isinstance(failure,self.module.DeliveryUnconfirmed))
        finally:widget.shutdown();parent.close();parent.deleteLater();APP.processEvents()


if __name__ == "__main__":
    try:
        unittest.main(argv=[sys.argv[0]], verbosity=2)
    finally:
        MANAGER.unload()
