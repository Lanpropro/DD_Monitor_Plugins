"""Offline room metadata and OAuth behavior through the public platform entry points."""
import importlib
import json
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from check_global_modules import package, remaining
from check_global_web_accounts import response


class TwitchTests(unittest.TestCase):
    def setUp(self):
        module = importlib.import_module(package.__name__ + '.twitch_platform')
        self.provider = module.TwitchPlatform()
        self.session = Mock()
        self.identity = {'user_id': '42', 'client_id': 'fixture', 'login': 'test', 'scopes': ['user:read:follows']}

    def test_twitch_rooms_and_live_status(self):
        self.assertEqual(self.provider.normalize('https://player.twitch.tv/?channel=Example'), 'twitch:example')
        for link in ('https://player.twitch.tv/?channel=a&channel=b', 'https://twitch.tv/videos', 'twitch:../b'):
            with self.assertRaises(ValueError):
                self.provider.normalize(link)
        http = importlib.import_module(package.__name__ + '.public_http')
        for stream in (None, {'type': 'live'}):
            user = {'displayName': 'Fixture', 'stream': stream, 'lastBroadcast': {'title': 'Demo'}}
            with patch.object(http.requests, 'post', return_value=response({'data': {'user': user}})) as request:
                room = self.provider.room_info('twitch:Example')
                self.assertEqual(room.room_id, 'twitch:example')
                self.assertEqual(room.live, bool(stream))
                self.assertEqual(request.call_args.kwargs['json']['variables'], {'login': 'example'})

    def test_twitch_oauth_client_mismatch_stops_before_profile(self):
        self.session.cookies = [SimpleNamespace(name='auth-token', value='fixture', domain='.twitch.tv')]
        self.session.ddm_oauth_client_id = 'other-fixture'
        self.session.get.return_value = response(self.identity)
        with self.assertRaisesRegex(RuntimeError, '客户端不匹配'):
            self.provider.account_info(self.session, lambda: False)
        self.session.get.assert_called_once()

    def test_twitch_oauth_identity_cancellation_and_permissions(self):
        with patch.object(self.provider, '_authorization', return_value=(self.identity, 'fixture')) as validate:
            self.assertEqual(self.provider.account_info(self.session, lambda: True), {})
            self.assertEqual(self.provider.follow_rooms(self.session, lambda: True), [])
            validate.assert_not_called()
            self.session.get.return_value = response({'data': [{'id': '42', 'display_name': 'Fixture'}]})
            self.assertEqual(self.provider.account_info(self.session, lambda: False)['uname'], 'Fixture')
            self.identity['scopes'] = []
            with self.assertRaisesRegex(RuntimeError, 'user:read:follows'):
                self.provider.follow_rooms(self.session, lambda: False)
            self.session.get.assert_called_once()

    def test_twitch_oauth_pagination_and_stalled_cursor(self):
        def page(names, cursor):
            return response({'data': [{'broadcaster_login': n} for n in names], 'pagination': {'cursor': cursor}})

        with patch.object(self.provider, '_authorization', return_value=(self.identity, 'fixture')):
            self.session.get.side_effect = [page(['Test'], 'next'), page(['TEST', 'Second'], '')]
            rooms = self.provider.follow_rooms(self.session, lambda: False)
            self.assertEqual([r['room_id'] for r in rooms], ['twitch:test', 'twitch:second'])
            self.assertEqual(self.session.get.call_args.kwargs['params']['after'], 'next')
            self.session.get.side_effect = [page(['Test'], 'next'), page(['Second'], 'next')]
            with self.assertRaisesRegex(RuntimeError, '分页没有前进'):
                self.provider.follow_rooms(self.session, lambda: False)


class YouTubeTests(unittest.TestCase):
    def setUp(self):
        self.provider = importlib.import_module(package.__name__ + '.youtube_platform').YouTubePlatform()
        self.channel = 'UC' + 'a' * 22

    def test_youtube_video_channel_and_handle_links(self):
        video = 'AbCd_123-45'
        for link, expected in [('youtu.be/' + video, video), ('www.youtube.com/watch?v=' + video, video),
                               ('www.youtube.com/live/' + video, video),
                               ('www.youtube.com/channel/' + self.channel + '/streams', self.channel),
                               ('youtube.com/@测试频道/live', '@测试频道')]:
            room = 'youtube:' + expected
            self.assertEqual(self.provider.normalize('https://' + link), room)
            self.assertEqual(self.provider.normalize(self.provider.room_url(room)), room)
        for invalid in ('https://youtu.be.evil.test/' + video, 'youtube:@bad/name',
                        'https://youtube.com/watch?v=' + video + '&v=' + video):
            with self.assertRaises(ValueError):
                self.provider.normalize(invalid)

    def test_youtube_channel_offline_and_vod_are_distinct(self):
        http = importlib.import_module(package.__name__ + '.public_http')
        channel = {'channelMetadataRenderer': {'title': 'Fixture'}}
        details = {'author': 'Owner', 'title': 'Fixture', 'isLiveContent': False}
        with patch.object(http.requests, 'get') as request:
            request.return_value.__enter__.return_value.text = 'ytInitialData = ' + json.dumps(channel)
            self.assertFalse(self.provider.room_info('youtube:@fixture').live)
            request.return_value.__enter__.return_value.text = 'ytInitialPlayerResponse = ' + json.dumps(
                {'videoDetails': details})
            with self.assertRaisesRegex(RuntimeError, '直播信息获取失败'):
                self.provider.room_info('youtube:AbCd_123-45')
            details.update(isLive=True, isLiveContent=True)
            request.return_value.__enter__.return_value.text = 'ytInitialPlayerResponse = ' + json.dumps(
                {'videoDetails': details})
            self.assertTrue(self.provider.room_info('youtube:AbCd_123-45').live)

    def test_youtube_oauth_cancel_expiry_and_subscription_pages(self):
        session = Mock()
        self.assertEqual(self.provider.account_info(session, lambda: True), {})
        self.assertEqual(self.provider.follow_rooms(session, lambda: True), [])
        session.get.assert_not_called()
        session.get.return_value = response({}, 401)
        with self.assertRaisesRegex(RuntimeError, '已过期'):
            self.provider.account_info(session, lambda: False)
        session.get.return_value = response({'sub': 'fixture', 'name': 'Fixture'})
        self.assertEqual(self.provider.account_info(session, lambda: False)['uid'], 'fixture')
        item = {'snippet': {'resourceId': {'channelId': self.channel}}}
        page = {'items': [item], 'nextPageToken': 'next'}
        session.get.side_effect = [response(page), response({'items': [item]})]
        rooms = self.provider.follow_rooms(session, lambda: False)
        self.assertEqual([r['room_id'] for r in rooms], ['youtube:' + self.channel])
        self.assertEqual(session.get.call_args.kwargs['params']['pageToken'], 'next')
        session.get.side_effect = [response(page), response(page)]
        with self.assertRaisesRegex(RuntimeError, '分页没有前进'):
            self.provider.follow_rooms(session, lambda: False)


if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0], *remaining])
