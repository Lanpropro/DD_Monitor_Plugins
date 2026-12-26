"""Offline room metadata and OAuth behavior through the public platform entry points."""
import importlib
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


if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0], *remaining])
