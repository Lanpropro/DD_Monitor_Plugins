"""Exercise room chat over loopback sockets, optionally against local workerd as well."""
import argparse
import asyncio
import sys
import time
from pathlib import Path
from unittest.mock import patch

from aiohttp import ClientSession, web

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins/match_sync"))
from watch_party_link import RoomLink
from watch_room_server import make_app

MOMENT = {"kind": "match", "at_ms": -2000}


async def expect(ws, kind):
    message = await ws.receive_json(timeout=5)
    assert message["type"] == kind, message
    return message


async def protocol(session, local, cloud=None):
    if cloud:
        async with session.post(cloud + "/rooms", json={"mode": "cloud"}) as response:
            response.raise_for_status()
            room = await response.json()
        url = cloud + "/rooms/" + room["code"] + "/live"
        create = dict(type="create", code=room["code"], host_key=room["owner"])
    else:
        url = local
        create = dict(type="create")
    async with session.ws_connect(url) as host, session.ws_connect(url) as guest, session.ws_connect(url) as legacy:
        await host.send_json(create)
        seat = await expect(host, "seat")
        await expect(host, "state")
        for ws in (guest, legacy):
            await ws.send_json(dict(type="join", code=seat["code"]))
            await expect(ws, "seat")
            await expect(host, "state")
            state = await expect(guest, "state")
        await expect(legacy, "state")
        await legacy.send_json(dict(type="chat", text="before handshake"))
        assert (await expect(legacy, "chat_error"))["reason"] == "unavailable"
        for ws in (host, guest):
            await ws.send_json(dict(type="ping"))
            assert (await expect(ws, "pong"))["chat"] is True
            await ws.send_json(dict(type="chat_ready"))
            assert (await expect(ws, "chat_ready"))["enabled"] is True
        for invalid in ({"text": 1}, {"text": "\n"}, {"text": " "}, {"text": "hi\u202e"},
                        {"text": "😃" * 201}, {"side": 1}, {"token": "private"}, {"moment": None},
                        {"moment": dict(MOMENT, kind="invalid")}, {"moment": dict(MOMENT, at_ms=True)},
                        {"moment": dict(MOMENT, at_ms=2 ** 53)}, {"moment": dict(MOMENT, room="secret")}):
            await host.send_json({"type": "chat", "text": "valid", **invalid})
            assert (await expect(host, "chat_error"))["reason"] == "invalid"
        # A full avatar can approach the size limit of a Worker socket attachment.
        await host.send_json(dict(type="profile", profile=dict(id="test", platform="bilibili", avatar="YWFh" * 512)))
        for ws in (host, guest, legacy):
            assert (await expect(ws, "members"))["revision"] == state["revision"]
        for n in range(4):
            message = dict(type="chat", text="😃" * 200 if n == 0 else f"你好！{n}")
            if n == 1:
                message["moment"] = MOMENT
            await host.send_json(message)
            response = await expect(guest, "chat")
            assert response == await expect(host, "chat")
            assert response == dict(message, side=0, server_ms=response["server_ms"])
            assert abs(response["server_ms"] - time.time() * 1000) < 10000
        # Re-announcing support must not reset the sender's rate limit.
        await host.send_json(dict(type="chat_ready"))
        await expect(host, "chat_ready")
        await host.send_json(dict(type="chat", text="too many"))
        assert (await expect(host, "chat_error"))["reason"] == "rate_limited"
        await guest.send_json(dict(type="chat", text="can still send"))
        assert (await expect(host, "chat"))["side"] == 1
        assert (await expect(guest, "chat"))["side"] == 1
        # An older client receives none of these broadcasts. The alignment revision is still valid.
        await legacy.send_json(dict(type="manual", revision=state["revision"]))
        for ws in (legacy, host, guest):
            result = await expect(ws, "measurement")
            assert result["manual"] and result["revision"] == state["revision"]


async def clients(session, endpoint, *, legacy=False):
    inbox, peer_inbox = asyncio.Queue(), asyncio.Queue()
    tasks = []
    links = []

    async def open_link(code, events):
        link = RoomLink(code, events.put_nowait, endpoint)
        links.append(link)
        assert not link.chat_supported and not link.send_chat("not seated")
        tasks.append(asyncio.create_task(link.connections(session)))
        while True:
            event = await asyncio.wait_for(events.get(), 5)
            assert event["type"] != "error", event
            if event["type"] == ("state" if legacy else "chat_ready"):
                break
        return link

    async def receive(events):
        while True:
            event = await asyncio.wait_for(events.get(), 5)
            assert event["type"] not in ("network", "error"), event
            if event["type"] == "chat":
                return event

    try:
        host = await open_link(None, inbox)
        guest = await open_link(host.code, peer_inbox)
        if legacy:
            await asyncio.sleep(.4)
            assert host.offset is not None and guest.online
            assert not host.chat_supported and not host.send_chat("unsupported")
            return
        assert host.chat_supported and guest.chat_supported
        assert not guest.send_chat("x" * 201)
        assert not guest.send_chat("clip", dict(MOMENT, url="bad"))
        assert guest.send_chat("🥇 精彩", MOMENT)
        message = await receive(inbox)
        assert message == await receive(peer_inbox)
        assert message["moment"] == MOMENT and message["side"] == 1
        assert host.offset is not None and guest.offset is not None
        # Queue a message immediately before dropping the transport. Resume must not replay it.
        assert guest.send_chat("stale")
        previous = tasks.pop()
        previous.cancel()
        await asyncio.gather(previous, return_exceptions=True)
        assert not guest.chat_supported
        assert (await asyncio.wait_for(peer_inbox.get(), 5)) == {"type": "chat_ready", "enabled": False}
        tasks.append(asyncio.create_task(guest.connections(session)))
        while True:
            event = await asyncio.wait_for(peer_inbox.get(), 5)
            if event["type"] == "chat_ready":
                break
            assert event["type"] not in ("chat", "error"), event
        assert guest.send_chat("resumed", dict(MOMENT, kind="clutch"))
        assert (await receive(inbox))["text"] == "resumed"
        assert (await receive(peer_inbox))["text"] == "resumed"
    finally:
        for link in links:
            link.stopped.set()
        await asyncio.wait_for(asyncio.gather(*tasks), 5)
        for link in links:
            assert not link.chat_supported and not link.send_chat("after close")


async def main(cloud):
    runner = web.AppRunner(make_app())
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        endpoint = f"ws://127.0.0.1:{runner.addresses[0][1]}/live"
        async with ClientSession() as session:
            await protocol(session, endpoint)
            await clients(session, endpoint)
            send = web.WebSocketResponse.send_json

            async def legacy_send(ws, data, *args, **kwargs):
                if data["type"] == "pong":
                    data.pop("chat", None)
                return await send(ws, data, *args, **kwargs)
            with patch.object(web.WebSocketResponse, "send_json", legacy_send):
                await clients(session, endpoint, legacy=True)
            print("PASS: room chat, moment schema, sender, opt-in, legacy, throttling, alignment")
            if cloud:
                await protocol(session, endpoint, cloud)
                print("PASS: same WebSocket checks on local Cloudflare Worker")
    finally:
        await runner.cleanup()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cloud", help="Local Worker URL")
    args = parser.parse_args()
    asyncio.run(main(args.cloud))
