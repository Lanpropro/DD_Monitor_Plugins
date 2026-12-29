"""Offline room metadata and OAuth behavior through the public platform entry points."""
import importlib
import io
import json
import os
import ssl
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import requests

from check_global_modules import package, remaining
from check_global_web_accounts import response


class TwitchTests(unittest.TestCase):
    def setUp(self):
        module = importlib.import_module(package.__name__ + '.twitch_platform')
        self.provider = module.TwitchPlatform()
        self.http = importlib.import_module(package.__name__ + '.public_http')
        self.session = Mock()
        self.identity = {'user_id': '42', 'client_id': 'fixture', 'login': 'test', 'scopes': ['user:read:follows']}

    def test_windows_trust_for_twitch_channel_direct_and_proxied(self):
        url = 'https://gql.twitch.tv/gql'
        def answer(session, request, **kwargs):
            self.assertEqual(request.url, url)
            self.assertIs(kwargs['verify'], True)
            adapter = session.get_adapter(url)
            context = adapter.poolmanager.connection_pool_kw['ssl_context']
            self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
            self.assertTrue(context.check_hostname)
            for proxy in ('http://proxy.invalid:8080', 'https://proxy.invalid:8443'):
                manager = adapter.proxy_manager_for(proxy)
                self.assertIs(manager.connection_pool_kw['ssl_context'], context)
                if proxy.startswith('https:'):
                    self.assertTrue(manager.proxy_config.ssl_context.check_hostname)
            return response({'data': {'user': {'displayName': 'xQc', 'stream': None}}})

        with patch.object(self.http, 'sys', SimpleNamespace(platform='win32')), patch.dict(os.environ, {}, clear=True), \
                patch.object(requests.Session, 'send', answer):
            room = self.provider.room_info('https://www.twitch.tv/xqc')
            self.assertEqual(room.room_id, 'twitch:xqc')

    def test_windows_tls_keeps_other_sessions_and_custom_ca_unchanged(self):
        for system, env, verify in (
                ('linux', {}, True), ('win32', {}, '/fixture.pem'),
                ('win32', {'REQUESTS_CA_BUNDLE': '/fixture.pem'}, True),
                ('win32', {'CURL_CA_BUNDLE': '/fixture.pem'}, True)):
            with self.subTest(system=system, env=env, verify=verify), patch.object(self.http, 'sys', SimpleNamespace(platform=system)), \
                    patch.dict(os.environ, env, clear=True), requests.Session() as session:
                session.verify = verify
                adapter = session.adapters['https://']
                self.http.configure_twitch_tls(session)
                self.assertIs(session.adapters['https://'], adapter)
                self.assertEqual(session.verify, verify)

        with patch.object(self.http, 'sys', SimpleNamespace(platform='win32')), \
                patch.dict(os.environ, {}, clear=True), requests.Session() as session:
            custom = Mock(spec=requests.adapters.HTTPAdapter)
            session.mount('https://', custom)
            self.http.configure_twitch_tls(session)
            self.assertIs(session.adapters['https://'], custom)

    def test_streamlink_windows_trust_is_limited_to_twitch(self):
        public = importlib.import_module(package.__name__ + '.public_live')
        for kind in ('twitch', 'chzzk', 'youtube'):
            streamlink = public.Streamlink({'http-timeout': 8, 'webbrowser': False})
            previous = streamlink.http.adapters['https://']
            with self.subTest(kind=kind), patch.object(self.http, 'sys', SimpleNamespace(platform='win32')), patch.dict(os.environ, {}, clear=True), \
                    patch.object(public, 'Streamlink', return_value=streamlink), \
                    patch.object(self.provider, 'kind', kind), patch.object(self.provider, 'parser') as parser:
                parser.return_value.streams.return_value = {}
                with self.assertRaisesRegex(RuntimeError, '取流失败'):
                    self.provider.play_url('twitch:fixture')
                parser.assert_called_once()
                adapter = streamlink.http.adapters['https://']
                if kind == 'twitch':
                    context = adapter.poolmanager.connection_pool_kw['ssl_context']
                    self.assertTrue(context.check_hostname)
                    self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
                else:
                    self.assertIs(adapter, previous)

    def test_twitch_rooms_and_live_status(self):
        self.assertEqual(self.provider.normalize('https://player.twitch.tv/?channel=Example'), 'twitch:example')
        for link in ('https://player.twitch.tv/?channel=a&channel=b', 'https://twitch.tv/videos', 'twitch:../b'):
            with self.assertRaises(ValueError):
                self.provider.normalize(link)
        for stream in (None, {'type': 'live'}):
            user = {'displayName': 'Fixture', 'stream': stream, 'lastBroadcast': {'title': 'Demo'}}
            with patch.object(requests.Session, 'post', return_value=response({'data': {'user': user}})) as request:
                room = self.provider.room_info('twitch:Example')
                self.assertEqual(room.room_id, 'twitch:example')
                self.assertEqual(room.live, bool(stream))
                self.assertEqual(request.call_args.kwargs['json']['variables'], {'login': 'example'})

    def test_channel_link_with_partial_metadata_while_offline(self):
        payload = {
            'data': {'user': {'displayName': 'xQc', 'stream': None, 'lastBroadcast': None, 'profileImageURL': None}},
            'errors': [{'path': ['user', 'lastBroadcast']}, {'path': ['user', 'profileImageURL']}],
        }
        with patch.object(requests.Session, 'post', return_value=response(payload)) as request:
            room = self.provider.room_info('https://www.twitch.tv/xqc')
        self.assertEqual((room.room_id, room.uname, room.live), ('twitch:xqc', 'xQc', False))
        self.assertTrue(room.extra['live_known'])
        request.assert_called_once()

    def test_room_error_reaches_add_dialog_without_private_data(self):
        from ddm.bili_workers import InfoResolver
        secret = 'fixture-private'
        for failure, code, attempts in [
                (requests.exceptions.ProxyError(secret), 'PROXY', 1),
                (requests.exceptions.InvalidProxyURL(secret), 'PROXY', 1),
                (requests.exceptions.SSLError(secret), 'TLS', 1),
                (requests.ConnectTimeout(secret), 'TIME', 2),
                (requests.ReadTimeout(secret), 'TIME', 2),
                (requests.ConnectionError(secret), 'NET', 2),
                (requests.RequestException(secret), 'REQ', 1),
                (requests.HTTPError(secret), 'HTTP', 1),
                (response({}, 403), '403', 1), (response({}, 407), '407', 1),
                (response({}, 429), '429', 1),
                (response({}, 502), '502', 2), (response({}, 503), '503', 2),
                (response({}, 504), '504', 2),
                (response({'errors': [{'message': secret}]}), 'GQL', 1),
                (response({'data': {'user': None}, 'errors': [{'path': ['user', 'lastBroadcast']}]}), 'GQL', 1),
                (response({'data': {'user': None}}), 'USER', 1),
                (response({'data': {}}), 'DATA', 1)]:
            proxies = {'https': 'http://name:' + secret + '@proxy.invalid:88'}
            with self.subTest(code=code), patch.object(requests.utils, 'get_environ_proxies',
                    return_value=proxies) as settings, patch.object(requests.Session, 'post',
                    side_effect=[failure, failure]) as post, patch('sys.stderr', new_callable=io.StringIO) as log:
                resolver = InfoResolver('twitch:xqc', platform=self.provider)
                resolver.run()
                self.assertTrue(resolver.error_message.startswith('[T1-P-' + code + ']'), resolver.error_message)
                self.assertEqual(post.call_count, attempts)
                settings.assert_called_with('https://gql.twitch.tv/gql')
                self.assertNotIn(secret, resolver.error_message + log.getvalue())
                self.assertNotIn('proxy.invalid', resolver.error_message + log.getvalue())

    def test_proxy_bypass_and_non_json_response(self):
        def answer(session, request, **kwargs):
            self.assertFalse(requests.utils.select_proxy(request.url, kwargs['proxies']))
            reply = response({})
            reply._content = b'<html>fixture-private</html>'
            return reply

        env = {'https_proxy': 'http://proxy.invalid:88', 'no_proxy': 'gql.twitch.tv'}
        with patch.dict(os.environ, env, clear=True), patch.object(requests.Session, 'send', answer):
            with self.assertRaisesRegex(RuntimeError, r'^\[T1-N-JSON\]') as error:
                self.provider.room_info('https://www.twitch.tv/xqc')
            self.assertNotIn('fixture-private', str(error.exception))

    def test_diagnostic_keeps_proxy_selection_from_request(self):
        def answer(session, request, **kwargs):
            self.assertTrue(requests.utils.select_proxy(request.url, kwargs['proxies']))
            os.environ['no_proxy'] = 'gql.twitch.tv'
            return response({}, 403)

        with patch.dict(os.environ, {'https_proxy': 'http://proxy.invalid:88'}, clear=True), \
                patch.object(requests.Session, 'send', answer):
            with self.assertRaisesRegex(RuntimeError, r'^\[T1-P-403\]'):
                self.provider.room_info('twitch:xqc')

    def test_live_type_normalization_and_unknown_status(self):
        for kind, expected in [(' LIVE ', True), ('rerun', False), ('unknown', None)]:
            user = {'displayName': 'X', 'stream': {'type': kind}}
            with self.subTest(kind=kind), patch.object(requests.Session, 'post', return_value=response({'data': {'user': user}})):
                if expected is None:
                    with self.assertRaisesRegex(RuntimeError, 'DATA'):
                        self.provider.room_info('twitch:xqc')
                else:
                    self.assertEqual(self.provider.room_info('twitch:xqc').live, expected)

    def test_retry_transient_failure_once_and_close_response(self):
        bad = response({}, 502)
        good = response({'data': {'user': {'displayName': 'xQc', 'stream': {'type': 'live'}}}})
        with patch.object(bad, 'close', wraps=bad.close) as close, patch.object(
                requests.Session, 'post', side_effect=[bad, good]) as post:
            room = self.provider.room_info('https://www.twitch.tv/xqc')
            self.assertEqual((room.room_id, room.uname, room.live), ('twitch:xqc', 'xQc', True))
            self.assertEqual(post.call_count, 2)
            close.assert_called_once()

    def test_invalid_stream_or_profile_is_not_offline(self):
        for user in ({}, {'displayName': 'X'}, {'stream': None}, {'displayName': ' ', 'stream': None},
                     *({'displayName': 'X', 'stream': s} for s in ([], {}, False, {'type': None}))):
            with self.subTest(user=user), patch.object(requests.Session, 'post', return_value=response({'data': {'user': user}})):
                with self.assertRaisesRegex(RuntimeError, 'DATA'):
                    self.provider.room_info('twitch:xqc')

    def test_optional_preview_failure_does_not_hide_live_channel(self):
        user = {'displayName': 'X', 'lastBroadcast': None, 'profileImageURL': 'https://[bad',
                'stream': {'type': 'live', 'previewImageURL': None}}
        payload = {'data': {'user': user}, 'errors': [{'path': ['user', 'stream', 'previewImageURL']}]}
        with patch.object(requests.Session, 'post', return_value=response(payload)):
            room = self.provider.room_info('twitch:xqc')
            self.assertTrue(room.live)
            self.assertFalse(room.face)
        for path in (['user', 'stream'], ['user', 'stream', 'type'], ['user', 'displayName'], []):
            payload['errors'].append({'path': path})
            with patch.object(requests.Session, 'post', return_value=response(payload)):
                with self.assertRaisesRegex(RuntimeError, 'GQL'):
                    self.provider.room_info('twitch:xqc')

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


def response_page(name, data):
    page = response({})
    page._content = (name + ' = ' + json.dumps(data)).encode()
    return page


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

    def test_youtube_public_watch_info_when_player_has_no_details(self):
        http = importlib.import_module(package.__name__ + '.public_http')
        video = 'AbCd_123-45'
        primary = {'title': {'runs': [{'text': 'Public '}, {'text': 'live'}]},
                   'viewCount': {'videoViewCountRenderer': {'isLive': True}}}
        owner = {'title': {'simpleText': 'Owner'}, 'navigationEndpoint': {'browseEndpoint': {'browseId': self.channel}},
                 'thumbnail': {'thumbnails': [{'url': 'https://yt3.ggpht.com/f'}]}}
        rows = [{'videoPrimaryInfoRenderer': primary},
                {'videoSecondaryInfoRenderer': {'owner': {'videoOwnerRenderer': owner}}}]
        watch = {'results': {'results': {'contents': rows}},
                 'secondaryResults': {'videoOwnerRenderer': {'title': {'simpleText': 'Wrong'}}}}
        data = {'currentVideoEndpoint': {'watchEndpoint': {'videoId': video}},
                'contents': {'twoColumnWatchNextResults': watch}}
        status = 'ytInitialPlayerResponse = {"playabilityStatus":{"status":"LOGIN_REQUIRED"}};'
        with patch.object(http.requests, 'get') as request:
            page = request.return_value.__enter__.return_value
            page.text = status + 'var ytInitialData = ' + json.dumps(data)
            for key in (video, self.channel, '@fixture'):
                info = self.provider.room_info('youtube:' + key)
                self.assertEqual((info.room_id, info.uname, info.title, info.live),
                                 ('youtube:' + key, 'Owner', 'Public live', True))
                self.assertEqual(info.face, 'https://yt3.ggpht.com/f')
            for key in ('Other123456', 'UC' + 'z' * 22):
                with self.assertRaises(RuntimeError):
                    self.provider.room_info('youtube:' + key)
            primary['viewCount']['videoViewCountRenderer']['isLive'] = False
            page.text = status + 'var ytInitialData = ' + json.dumps(data)
            with self.assertRaises(RuntimeError):
                self.provider.room_info('youtube:' + video)
            watch['results']['results']['contents'] = []
            watch['secondaryResults'] = {'contents': rows}
            primary['viewCount']['videoViewCountRenderer']['isLive'] = True
            page.text = status + 'var ytInitialData = ' + json.dumps(data)
            with self.assertRaises(RuntimeError):
                self.provider.room_info('youtube:' + video)

    def test_youtube_public_player_assignments_and_optional_artwork(self):
        http = importlib.import_module(package.__name__ + '.public_http')
        details = {'videoId': 'AbCd_123-45', 'author': 'Owner', 'title': 'Live', 'isLive': True,
                   'channelId': self.channel, 'thumbnail': None}
        player = json.dumps({'videoDetails': details})
        for page in (
            'window["ytInitialPlayerResponse"] = ' + player,
            "window['ytInitialPlayerResponse'] = " + player,
            'ytInitialPlayerResponse = load(); var ytInitialPlayerResponse = ' + player,
            'ytInitialPlayerResponse = {}; ytInitialPlayerResponse = ' + player + ';ytInitialData = dynamic()',
            'ytInitialPlayerResponse = ' + player + '; ytInitialData = {"videoOwnerRenderer":{"navigationEndpoint":null}}',
        ):
            with self.subTest(page=page), patch.object(http.requests, 'get') as request:
                request.return_value.__enter__.return_value.text = page
                info = self.provider.room_info('https://www.youtube.com/live/AbCd_123-45?si=fixture')
                self.assertEqual((info.uname, info.title, info.live, info.face), ('Owner', 'Live', True, ''))
                self.assertEqual(info.room_id, 'youtube:AbCd_123-45')
                self.assertNotIn('cookies', request.call_args.kwargs)

    def test_youtube_wrong_video_and_restricted_page_do_not_return_another_room(self):
        http = importlib.import_module(package.__name__ + '.public_http')
        other = {'videoId': 'Other123456', 'author': 'Other', 'title': 'Private', 'isLive': True}
        for payload, reason in (
            ({'videoDetails': other}, '不匹配'),
            ({'playabilityStatus': {'status': 'LOGIN_REQUIRED', 'reason': 'private-detail'}}, '登录'),
            ({'videoDetails': dict(other, videoId='AbCd_123-45', isLiveContent=False)}, '直播视频'),
            ({}, '页面'),
        ):
            with self.subTest(reason=reason), patch.object(http.requests, 'get') as request:
                request.return_value.__enter__.return_value.text = 'ytInitialPlayerResponse = ' + json.dumps(payload)
                with self.assertRaises(RuntimeError) as raised:
                    self.provider.room_info('https://youtu.be/AbCd_123-45')
                message = getattr(raised.exception, 'user_message', '')
                self.assertIn(reason, message)
                self.assertNotIn('private-detail', message)
                self.assertNotIn('Other123456', message)

    def test_youtube_metadata_transport_errors_reach_the_host(self):
        http = importlib.import_module(package.__name__ + '.public_http')
        for error in (http.requests.Timeout, http.requests.ConnectionError, http.requests.HTTPError):
            with self.subTest(error=error), patch.object(http.requests, 'get', side_effect=error('private')):
                with self.assertRaises(error):
                    self.provider.room_info('youtube:AbCd_123-45')

    def _channel_pages(self):
        video = 'AbCd_123-45'
        upcoming = {'videoId': '12345_abcde', 'channelId': self.channel, 'isUpcoming': True,
                    'isLiveContent': True, 'title': 'Tomorrow', 'author': 'Owner'}
        live = {'videoDetails': upcoming, 'playabilityStatus': {'status': 'LIVE_STREAM_OFFLINE'}}
        badge = {'thumbnailBadgeViewModel': {'text': 'PREMIERE', 'badgeStyle': 'THUMBNAIL_OVERLAY_BADGE_STYLE_LIVE'}}
        card = {'contentType': 'LOCKUP_CONTENT_TYPE_VIDEO', 'contentId': video,
                'contentImage': {'thumbnailViewModel': {'overlays': [
                    {'thumbnailBottomOverlayViewModel': {'badges': [badge]}}]}},
                'metadata': {'lockupMetadataViewModel': {'title': {'content': 'Premiere now'}}},
                'rendererContext': {'commandContext': {'onTap': {'innertubeCommand': {
                    'watchEndpoint': {'videoId': video}}}}}}
        tab = {'selected': True, 'endpoint': {'commandMetadata': {'webCommandMetadata': {'url': '/@fixture/videos'}}},
               'content': {'richGridRenderer': {'contents': [{'richItemRenderer': {
                   'content': {'lockupViewModel': card}}}]}}}
        videos = {'metadata': {'channelMetadataRenderer': {'externalId': self.channel,
                   'vanityChannelUrl': 'https://www.youtube.com/@fixture'}},
                  'contents': {'twoColumnBrowseResultsRenderer': {'tabs': [{'tabRenderer': tab}]}}}
        return live, videos, tab, card, badge['thumbnailBadgeViewModel']

    def test_current_premiere_wins_over_schedule_without_replacing_subscription_id(self):
        http = importlib.import_module(package.__name__ + '.public_http')
        live, videos, _, card, _ = self._channel_pages()
        def read(url, **kwargs):
            return response_page('ytInitialData', videos) if url.endswith('/videos') else response_page(
                'ytInitialPlayerResponse', live)

        for raw in (self.channel, '@fixture'):
            room = 'youtube:' + raw
            standard = self.provider.room_url(room)
            with patch.object(http.requests, 'get', side_effect=read) as request:
                result = self.provider.rooms_status([room])[room]
                self.assertEqual((result['room_id'], result['live'], result['title']), (room, True, 'Premiere now'))
                self.assertTrue(result['is_premiere'])
                self.assertEqual(self.provider.room_url(room), 'https://www.youtube.com/watch?v=' + card['contentId'])
                self.assertEqual(request.call_count, 2)
                live['videoDetails'].update(isLive=True, isUpcoming=False, title='Regular live')
                live['playabilityStatus']['status'] = 'OK'
                current = self.provider.rooms_status([room])[room]
                self.assertTrue(current['live'])
                self.assertFalse(current.get('is_premiere'))
                self.assertEqual(current['title'], 'Regular live')
                self.assertEqual(self.provider.room_url(room), standard)
                self.assertEqual(request.call_args.args[0], standard)
                self.assertEqual(request.call_count, 3)
            live, videos, _, card, _ = self._channel_pages()

    def test_never_select_schedule_replay_foreign_channel_or_hidden_tab(self):
        http = importlib.import_module(package.__name__ + '.public_http')
        room = 'youtube:' + self.channel
        for case in ('scheduled', 'replay', 'other', 'hidden', 'home', 'mismatch', 'invalid', 'menu'):
            live, videos, tab, card, badge = self._channel_pages()
            if case == 'scheduled':
                badge['badgeStyle'] = 'THUMBNAIL_OVERLAY_BADGE_STYLE_DEFAULT'
            elif case == 'replay':
                badge['text'] = '42:00'
            elif case == 'other':
                videos['metadata']['channelMetadataRenderer']['externalId'] = 'UC' + 'b' * 22
            elif case == 'hidden':
                tab['selected'] = False
            elif case == 'home':
                tab['endpoint']['commandMetadata']['webCommandMetadata']['url'] = '/@fixture'
            elif case == 'mismatch':
                card['contentId'] = 'x' * 11
            elif case == 'invalid':
                card['contentId'] = '../watch?q=bad'
            else:
                card['menu'] = card.pop('contentImage')
            with self.subTest(case=case), patch.object(http.requests, 'get', side_effect=[
                    response_page('ytInitialPlayerResponse', live), response_page('ytInitialData', videos)]):
                result = self.provider.room_info(room)
                self.assertFalse(result.live or result.extra.get('is_premiere'))
                self.assertTrue(self.provider.room_url(room).endswith('/live'))

    def test_direct_premiere_and_waiting_room_are_distinct(self):
        http = importlib.import_module(package.__name__ + '.public_http')
        player, _, _, _, _ = self._channel_pages()
        details = player['videoDetails']
        room = 'youtube:' + details['videoId']
        page = {'playerOverlays': {'playerOverlayRenderer': {'liveIndicatorText': {'simpleText': 'Premiere'}}}}
        with patch.object(http.requests, 'get') as request:
            for active in (True, False):
                details.update(isUpcoming=not active, isLive=active)
                player['playabilityStatus']['status'] = 'OK' if active else 'LIVE_STREAM_OFFLINE'
                resp = response_page('ytInitialPlayerResponse', player)
                resp._content += (';ytInitialData = ' + json.dumps(page)).encode()
                request.return_value = resp
                info = self.provider.room_info(room)
                self.assertEqual(info.live, active)
                self.assertEqual(bool(info.extra.get('is_premiere')), active)
            self.assertEqual(request.call_count, 2)

    def test_premiere_ends_and_waiting_count_is_not_a_broadcast(self):
        http = importlib.import_module(package.__name__ + '.public_http')
        _, videos, tab, card, _ = self._channel_pages()
        room = 'youtube:' + self.channel
        page = {'channelMetadataRenderer': {'title': 'Owner', 'externalId': self.channel}}
        first = response_page('ytInitialData', videos)
        tab['content']['richGridRenderer']['contents'] = []
        with patch.object(http.requests, 'get', side_effect=[response_page('ytInitialData', page), first,
                response_page('ytInitialData', page), response_page('ytInitialData', videos)]):
            self.assertTrue(self.provider.room_info(room).extra['is_premiere'])
            self.assertFalse(self.provider.room_info(room).live)
            self.assertTrue(self.provider.room_url(room).endswith('/live'))

        primary = {'title': {'simpleText': 'Waiting'},
                   'viewCount': {'videoViewCountRenderer': {'isLive': True,
                       'viewCount': {'runs': [{'text': '42'}, {'text': ' waiting'}]}}}}
        owner = {'title': {'simpleText': 'Owner'}, 'navigationEndpoint': {'browseEndpoint': {'browseId': self.channel}}}
        data = {'currentVideoEndpoint': {'watchEndpoint': {'videoId': card['contentId']}},
                'contents': {'twoColumnWatchNextResults': {'results': {'results': {'contents': [
                    {'videoPrimaryInfoRenderer': primary},
                    {'videoSecondaryInfoRenderer': {'owner': {'videoOwnerRenderer': owner}}}]}}}}}
        video = 'youtube:' + card['contentId']
        with patch.object(http.requests, 'get', return_value=response_page('ytInitialData', data)):
            self.assertFalse(self.provider.room_info(video).live)
        primary['viewCount']['videoViewCountRenderer']['viewCount']['runs'][1]['text'] = ' watching now'
        primary['dateText'] = {'simpleText': 'Premiere in progress. Started 1 minute ago'}
        with patch.object(http.requests, 'get', return_value=response_page('ytInitialData', data)):
            self.assertTrue(self.provider.room_info(video).extra['is_premiere'])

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
