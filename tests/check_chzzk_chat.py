"""Guest CHZZK chat transport against a local fixture; no live accounts or messages."""
import argparse
import asyncio
import importlib
import json
import os
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import AsyncMock, Mock, patch

from aiohttp import web


parser = argparse.ArgumentParser()
parser.add_argument('--host', type=Path, required=True)
args, remaining = parser.parse_known_args()
sys.path.insert(0, str(args.host.resolve()))
os.environ['DDM_NO_SAVE'] = '1'

package = types.ModuleType('chzzk_chat_fixture')
package.__path__ = [str(Path(__file__).resolve().parents[1] / 'plugins/global_live')]
sys.modules[package.__name__] = package
platform = importlib.import_module(package.__name__ + '.chzzk').ChzzkPlatform()
chat = importlib.import_module(package.__name__ + '.chzzk_danmaku')
ROOM = 'chzzk:' + 'a' * 32
ROW = {'msg': '한글 💛', 'uid': 'viewer', 'profile': json.dumps({'nickname': '시청자'}),
       'msgTypeCode': 1, 'msgStatusType': 'NORMAL'}


class ChatTests(unittest.IsolatedAsyncioTestCase):
    def test_chat_parser_skips_hidden_or_non_chat_and_keeps_good_rows(self):
        rows = [None, dict(ROW, msgStatusType='HIDDEN'), dict(ROW, msgTypeCode=10), dict(ROW, msg='   '),
                ROW, dict(ROW, profile='{'), dict(ROW, uid=None, profile={'userIdHash': 'alt', 'nickname': 'viewer2'})]
        self.assertEqual(list(chat.chat_events(rows)), [
            {'kind': 'danmaku', 'uid': 'viewer', 'uname': '시청자', 'text': '한글 💛'},
            {'kind': 'danmaku', 'uid': 'viewer', 'uname': '匿名', 'text': '한글 💛'},
            {'kind': 'danmaku', 'uid': 'alt', 'uname': 'viewer2', 'text': '한글 💛'},
        ])

    async def test_restricted_or_inactive_channels_do_not_open_chat(self):
        for detail, reason in [(None, '未开播'), ({'status': 'CLOSE'}, '未开播'),
                               ({'status': 'OPEN', 'adult': True, 'chatChannelId': 'fixture'}, '年龄验证'),
                               ({'status': 'OPEN', 'chatActive': False, 'chatChannelId': 'fixture'}, '未开放'),
                               ({'status': 'OPEN'}, '未开放')]:
            with self.subTest(detail=detail):
                client = platform.danmaku_client(ROOM)
                statuses = []
                client.status.connect(statuses.append)
                session = Mock()
                with patch.object(chat, '_content', AsyncMock(return_value=detail)) as content, \
                        patch.object(chat.asyncio, 'sleep', AsyncMock()) as pause:
                    await client._websocket(session, 0)
                self.assertIn(reason, statuses[-1])
                content.assert_awaited_once()
                session.ws_connect.assert_not_called()
                pause.assert_awaited_once_with(30)

    async def test_guest_heartbeat_and_reconnect_resolves_new_chat_channel(self):
        joins, token_queries, pongs, statuses, events = [], [], [], [], []
        results = asyncio.Event()

        async def detail(request):
            self.assertEqual(request.match_info['channel'], 'a' * 32)
            return web.json_response({'code': 200, 'content': {
                'status': 'OPEN', 'chatChannelId': f'room{len(joins) + 1}'}})

        async def token(request):
            token_queries.append(dict(request.query))
            return web.json_response({'code': 200, 'content': {'accessToken': 'fixture'}})

        async def websocket(request):
            peer = web.WebSocketResponse()
            await peer.prepare(request)
            joins.append(await peer.receive_json(timeout=2))
            await peer.send_json({'cmd': 10100, 'retCode': 0})
            await peer.send_json({'cmd': 0})
            pongs.append(await peer.receive_json(timeout=2))
            await peer.send_str('malformed')
            await peer.send_json({'cmd': 93101, 'cid': 'another-room', 'bdy': [ROW]})
            await peer.send_json({'cmd': 93101, 'cid': joins[-1]['cid'], 'bdy': [ROW]})
            if len(joins) == 1:
                await peer.close()
            else:
                await peer.receive()
            return peer

        def received(event):
            events.append(event)
            if len(events) == 2:
                results.set()

        app = web.Application()
        app.add_routes([web.get('/detail/{channel}', detail), web.get('/token', token), web.get('/chat', websocket)])
        runner = web.AppRunner(app)
        await runner.setup()
        try:
            site = web.TCPSite(runner, '127.0.0.1', 0)
            await site.start()
            base = f'127.0.0.1:{runner.addresses[0][1]}'
            client = platform.danmaku_client(ROOM)
            client.message.connect(received)
            client.status.connect(statuses.append)
            with patch.multiple(chat, LIVE_DETAIL=f'http://{base}/detail/{{channel}}',
                                GUEST_TOKEN=f'http://{base}/token', CHAT_SOCKET=f'ws://{base}/chat'), \
                    patch.object(chat, 'request_proxy', return_value=None):
                task = asyncio.create_task(client._main())
                try:
                    await asyncio.wait_for(results.wait(), 6)
                finally:
                    client.stop()
                    with self.assertRaises(asyncio.CancelledError):
                        await asyncio.wait_for(task, 2)
            self.assertEqual([join['cid'] for join in joins], ['room1', 'room2'])
            self.assertTrue(all(join['bdy'] == {'uid': None, 'devType': 2001, 'accTkn': 'fixture', 'auth': 'READ'}
                                for join in joins))
            self.assertEqual(token_queries, [{'channelId': channel, 'chatType': 'STREAMING'}
                                             for channel in ('room1', 'room2')])
            self.assertEqual(pongs, [{'ver': '3', 'cmd': 10000}] * 2)
            self.assertEqual([event['text'] for event in events], [ROW['msg']] * 2)
            self.assertEqual(statuses.count('已连接'), 2)
        finally:
            await runner.cleanup()


if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0]] + remaining)
