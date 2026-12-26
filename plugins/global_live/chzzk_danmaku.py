"""Receive ordinary CHZZK live chat over the public guest WebSocket."""
import asyncio
import json

import aiohttp

from ddm.global_danmaku import request_proxy
from ddm.live_danmaku import LiveDanmakuClient, MAX_PACKET


LIVE_DETAIL = 'https://api.chzzk.naver.com/service/v2/channels/{channel}/live-detail'
GUEST_TOKEN = 'https://comm-api.game.naver.com/nng_main/v1/chats/access-token'
CHAT_SOCKET = 'wss://kr-ss1.chat.naver.com/chat'


def chat_events(rows):
    if not isinstance(rows, list):
        return
    for row in rows:
        if (not isinstance(row, dict) or row.get('msgTypeCode') != 1
                or row.get('msgStatusType') != 'NORMAL'):
            continue
        text = row.get('msg')
        if not isinstance(text, str) or not text.strip():
            continue
        profile = row.get('profile')
        if isinstance(profile, str):
            try:
                profile = json.loads(profile)
            except ValueError:
                profile = None
        if not isinstance(profile, dict):
            profile = {}
        uid = row.get('uid') or profile.get('userIdHash')
        name = profile.get('nickname')
        yield {'kind': 'danmaku', 'text': text,
               'uid': uid if isinstance(uid, str) else '',
               'uname': name if isinstance(name, str) and name else '匿名'}


async def _content(session, url, headers, *, params=None):
    async with session.get(url, headers=headers, params=params, proxy=request_proxy(url)) as response:
        response.raise_for_status()
        payload = await response.json()
    if not isinstance(payload, dict) or payload.get('code') != 200:
        raise ValueError('CHZZK chat API rejected the request')
    return payload.get('content')


class ChzzkDanmakuClient(LiveDanmakuClient):
    async def _websocket(self, session, retries):
        origin = self.platform.origin.rstrip('/')
        headers = {'Origin': origin, 'Referer': self.platform.room_url(self.room_id)}
        channel = self.room_id.split(':', 1)[1]
        detail = await _content(session, LIVE_DETAIL.format(channel=channel), headers)
        if detail is not None and (not isinstance(detail, dict) or detail.get('status') not in ('OPEN', 'CLOSE')):
            raise ValueError('Invalid CHZZK live status')
        chat_channel = detail.get('chatChannelId') if detail else None
        if not detail or detail['status'] != 'OPEN':
            self.status.emit('主播未开播')
        elif detail.get('adult'):
            self.status.emit('该直播的弹幕需要年龄验证')
        elif detail.get('chatActive') is False or not isinstance(chat_channel, str) or not chat_channel:
            self.status.emit('该直播未开放弹幕')
        else:
            await self._receive_chat(session, headers, chat_channel)
            return
        await asyncio.sleep(30)

    async def _receive_chat(self, session, headers, chat_channel):
        content = await _content(session, GUEST_TOKEN, headers,
                                 params={'channelId': chat_channel, 'chatType': 'STREAMING'})
        token = content.get('accessToken') if isinstance(content, dict) else None
        if not isinstance(token, str) or not token:
            raise ValueError('Missing CHZZK guest token')
        async with session.ws_connect(CHAT_SOCKET, headers=headers, proxy=request_proxy(CHAT_SOCKET),
                heartbeat=20, timeout=aiohttp.ClientWSTimeout(ws_receive=60, ws_close=1),
                max_msg_size=MAX_PACKET) as socket:
            await socket.send_json({'ver': '3', 'cmd': 100, 'svcid': 'game', 'cid': chat_channel, 'tid': 1,
                                    'bdy': {'uid': None, 'devType': 2001, 'accTkn': token, 'auth': 'READ'}})
            ready = await socket.receive_json(timeout=8)
            if not isinstance(ready, dict) or ready.get('cmd') != 10100 or ready.get('retCode') != 0:
                raise ValueError('CHZZK guest connection rejected')
            self._connected = True
            self.status.emit('已连接')
            async for packet in socket:
                if packet.type == aiohttp.WSMsgType.ERROR:
                    raise OSError('CHZZK WebSocket receive error')
                if packet.type != aiohttp.WSMsgType.TEXT:
                    continue
                try:
                    frame = packet.json()
                except ValueError:
                    continue
                if not isinstance(frame, dict):
                    continue
                if frame.get('cmd') == 0:
                    await socket.send_json({'ver': '3', 'cmd': 10000})
                elif frame.get('cmd') == 93101 and frame.get('cid') in (None, chat_channel):
                    for event in chat_events(frame.get('bdy')):
                        self.message.emit(event)
        raise OSError('CHZZK WebSocket closed')
