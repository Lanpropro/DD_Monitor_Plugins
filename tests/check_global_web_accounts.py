"""Offline website-login identity, complete follow pagination and cancellation regression."""
import argparse
import importlib.util
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

import requests


def response(payload, status=200):
    reply = requests.Response()
    reply.status_code = status
    reply._content = json.dumps(payload).encode()
    reply._content_consumed = True
    return reply


class WebAccountsTests(unittest.TestCase):
    def twitch_session(self, *payloads):
        session = requests.Session()
        session.cookies.set('auth-token', 'fixture-only', domain='.twitch.tv', secure=True)
        session.post = Mock(side_effect=[response(payload) for payload in payloads])
        self.addCleanup(session.close)
        return session

    def follows(self, names, *, next_page=False, cursor='next'):
        return {'data': {'currentUser': {'follows': {'edges': [
            {'cursor': cursor, 'node': {'login': name, 'displayName': name}} for name in names],
            'pageInfo': {'hasNextPage': next_page}}}}}

    def test_twitch_no_client_configuration_and_identity(self):
        session = self.twitch_session({'data': {'currentUser': {'id': '123', 'login': 'fixture'}}})
        self.assertEqual(web.twitch_account(session, lambda: False)['uid'], '123')
        self.assertEqual(session.post.call_args.kwargs['headers']['Authorization'], 'OAuth fixture-only')

    def test_twitch_pagination_deduplication_and_progress(self):
        session = self.twitch_session(self.follows(['One'], next_page=True), self.follows(['one', 'Two']))
        session.ddm_follow_progress = Mock()
        result = web.twitch_follows(session, lambda: False)
        self.assertEqual([room['room_id'] for room in result], ['twitch:one', 'twitch:two'])
        self.assertEqual(session.post.call_args.kwargs['json']['variables']['after'], 'next')
        self.assertEqual([call.args[0] for call in session.ddm_follow_progress.call_args_list], [1, 2])

    def test_twitch_no_partial_success_on_failed_second_page(self):
        session = self.twitch_session(self.follows(['One'], next_page=True))
        session.post.side_effect = [response(self.follows(['One'], next_page=True)), response({}, 503)]
        with self.assertRaises(requests.HTTPError):
            web.twitch_follows(session, lambda: False)

    def test_twitch_stalled_cursor(self):
        session = self.twitch_session(self.follows(['One'], next_page=True), self.follows(['Two'], next_page=True))
        with self.assertRaisesRegex(RuntimeError, '分页没有前进'):
            web.twitch_follows(session, lambda: False)

    def test_twitch_signed_out_and_cancelled(self):
        session = self.twitch_session({'data': {'currentUser': None}})
        with self.assertRaises(api.LoginRequiredError):
            web.twitch_account(session, lambda: False)
        self.assertEqual(web.twitch_follows(session, lambda: True), [])
        self.assertEqual(session.post.call_count, 1)

    def youtube_session(self, data, *, logged=True):
        session = requests.Session()
        session.cookies.set('SAPISID', 'fixture-cookie', domain='.youtube.com', secure=True)
        config = {'LOGGED_IN': logged, 'DATASYNC_ID': 'fixture-internal-identity',
                  'INNERTUBE_CONTEXT': {'client': {'clientName': 'WEB', 'clientVersion': 'fixture'}}}
        page = response({})
        page._content = ('ytcfg.set(' + json.dumps(config) + ');var ytInitialData = ' + json.dumps(data) + ';').encode()
        session.get = Mock(return_value=page)
        self.addCleanup(session.close)
        return session

    def channel(self, letter):
        return {'channelRenderer': {'channelId': 'UC' + letter * 22, 'title': {'simpleText': letter}}}

    def continuation(self, token):
        return {'continuationItemRenderer': {'continuationEndpoint': {'continuationCommand': {'token': token}}}}

    def test_youtube_login_ignores_scripts_and_subscription_payload(self):
        session = self.youtube_session({})
        page = session.get.return_value
        page._content = (b'ytcfg.set(dynamic);ytcfg.set({key: value});' +
                         page._content.replace(b'ytInitialData = {}', b'ytInitialData = load()'))
        session.post = Mock(return_value=response({'activeAccountHeaderRenderer': {
            'accountName': {'simpleText': 'Fixture'}}}))
        self.assertEqual(web.youtube_account(session, lambda: False)['uname'], 'Fixture')
        with self.assertRaisesRegex(RuntimeError, '订阅页面'):
            web.youtube_follows(session, lambda: False)
        page._content += b'window["ytInitialData"] = {"contents":{"messageRenderer":{}}};'
        self.assertEqual(web.youtube_follows(session, lambda: False), [])

    def test_youtube_invalid_config_is_not_a_network_error(self):
        session = self.youtube_session({})
        session.get.return_value._content = b'ytcfg.set({broken});'
        with self.assertRaisesRegex(RuntimeError, '登录配置'):
            web.youtube_account(session, lambda: False)

    def test_youtube_starts_at_signin(self):
        platform = importlib.import_module(spec.name + '.youtube_platform').YouTubePlatform
        self.assertEqual(platform.browser_login_url, 'https://www.youtube.com/signin')

    def test_youtube_account_requires_verified_header(self):
        session = self.youtube_session({})
        session.post = Mock(return_value=response({'activeAccountHeaderRenderer': {
            'accountName': {'simpleText': 'Fixture'}, 'accountPhoto': {'thumbnails': []}}}))
        account = web.youtube_account(session, lambda: False)
        self.assertEqual(account['uname'], 'Fixture')
        self.assertNotIn('fixture-internal-identity', json.dumps(account))
        self.assertNotIn('fixture-cookie', json.dumps(account))
        session.post.return_value = response({})
        with self.assertRaises(api.LoginRequiredError):
            web.youtube_account(session, lambda: False)

    def test_youtube_verified_page_is_consumed_once_then_refreshes(self):
        session = self.youtube_session(self.subscription_page(self.channel('a')))
        session.post = Mock(return_value=response({'activeAccountHeaderRenderer': {
            'accountName': {'simpleText': 'Fixture'}}}))
        web.youtube_account(session, lambda: False)
        session.get.return_value = self.youtube_session(self.subscription_page(self.channel('b'))).get.return_value
        self.assertEqual([row['uname'] for row in web.youtube_follows(session, lambda: False)], ['a'])
        session.get.assert_called_once()
        self.assertEqual([row['uname'] for row in web.youtube_follows(session, lambda: False)], ['b'])
        self.assertEqual(session.get.call_count, 2)

    def test_youtube_rejected_identity_discards_previous_page(self):
        session = self.youtube_session(self.subscription_page(self.channel('a')))
        session.post = Mock(side_effect=[response({'activeAccountHeaderRenderer': {
            'accountName': {'simpleText': 'Fixture'}}}), response({})])
        web.youtube_account(session, lambda: False)
        with self.assertRaises(api.LoginRequiredError):
            web.youtube_account(session, lambda: False)
        session.get.return_value = self.youtube_session({}, logged=False).get.return_value
        with self.assertRaises(api.LoginRequiredError):
            web.youtube_follows(session, lambda: False)
        self.assertEqual(session.get.call_count, 3)

    @patch('time.sleep')
    def test_youtube_recovers_timeout_and_temporary_page_error_without_restarting(self, sleep):
        session = self.youtube_session(self.subscription_page(self.channel('a'), self.continuation('next')))
        session.get.side_effect = [requests.Timeout(), session.get.return_value]
        session.post = Mock(side_effect=[response({'activeAccountHeaderRenderer': {
            'accountName': {'simpleText': 'Fixture'}}}), response({}, 503),
            response(self.appended(self.channel('b')))])
        web.youtube_account(session, lambda: False)
        self.assertEqual([row['uname'] for row in web.youtube_follows(session, lambda: False)], ['a', 'b'])
        self.assertEqual(session.get.call_count, 2)
        self.assertEqual([c.kwargs['json'].get('continuation') for c in session.post.call_args_list],
                         [None, 'next', 'next'])
        self.assertEqual(sleep.call_count, 2)

    @patch('time.sleep')
    def test_youtube_retry_limit_shared_across_account_and_list(self, sleep):
        session = self.youtube_session(self.subscription_page(self.channel('a'), self.continuation('next')))
        session.post = Mock(side_effect=[requests.ConnectionError(), response({'activeAccountHeaderRenderer': {
            'accountName': {'simpleText': 'Fixture'}}}), response({}, 502), requests.Timeout()])
        web.youtube_account(session, lambda: False)
        with self.assertRaises(requests.Timeout):
            web.youtube_follows(session, lambda: False)
        self.assertEqual(session.post.call_count, 4)
        self.assertEqual(sleep.call_count, 2)

    @patch('time.sleep')
    def test_youtube_no_retry_on_rejection_rate_limit_or_tls_error(self, sleep):
        busy = response({}, 503)
        busy.headers['Retry-After'] = '60'
        for failure in (response({}, 401), response({}, 403), response({}, 429), busy,
                        requests.exceptions.SSLError(), requests.exceptions.ProxyError()):
            with self.subTest(failure=failure):
                session = self.youtube_session({})
                session.get.side_effect = [failure]
                with self.assertRaises(requests.RequestException):
                    web.youtube_account(session, lambda: False)
                session.get.assert_called_once()
        sleep.assert_not_called()

    @patch('time.sleep')
    def test_youtube_cancellation_during_backoff_stops_requests(self, sleep):
        session = self.youtube_session({})
        session.get.side_effect = requests.Timeout()
        self.assertEqual(web.youtube_account(session, lambda: sleep.called), {})
        session.get.assert_called_once()

    @patch('time.sleep')
    def test_youtube_cancel_retry_on_second_page_discards_partial_list(self, sleep):
        session = self.youtube_session(self.subscription_page(self.channel('a'), self.continuation('next')))
        session.post = Mock(return_value=response({}, 503))
        self.assertEqual(web.youtube_follows(session, lambda: sleep.called), [])
        session.post.assert_called_once()
        sleep.assert_called_once()

    def test_youtube_pagination_deduplicates_and_skips_sidebar(self):
        session = self.youtube_session({'contents': {'items': [self.channel('a'), self.continuation('next')]},
                                        'sidebar': self.channel('z')})
        session.post = Mock(return_value=response({'onResponseReceivedActions': [{
            'appendContinuationItemsAction': {'continuationItems': [self.channel('a'), self.channel('b')]}}]}))
        rooms = web.youtube_follows(session, lambda: False)
        self.assertEqual([room['room_id'] for room in rooms], ['youtube:UC' + 'a' * 22, 'youtube:UC' + 'b' * 22])
        self.assertEqual(session.post.call_args.kwargs['json']['continuation'], 'next')
        self.assertTrue(session.post.call_args.kwargs['headers']['Authorization'].startswith('SAPISIDHASH '))

    def subscription_page(self, *rows):
        section = {'itemSectionRenderer': {'contents': list(rows)}}
        tab = {'selected': True, 'content': {'sectionListRenderer': {'contents': [section]}}}
        return {'contents': {'twoColumnBrowseResultsRenderer': {'tabs': [{'tabRenderer': tab}]}}}

    def appended(self, *rows):
        return {'onResponseReceivedActions': [{'appendContinuationItemsAction': {'continuationItems': list(rows)}}]}

    def test_youtube_follows_only_the_active_subscription_list(self):
        for area in ('unselected_tab', 'sidebar', 'channel_menu'):
            with self.subTest(area=area):
                channel = self.channel('a')
                page = self.subscription_page(channel, self.continuation('next'))
                browse = page['contents']['twoColumnBrowseResultsRenderer']
                unrelated = {'items': [self.channel('z'), self.continuation('other')]}
                if area == 'unselected_tab':
                    browse['tabs'].insert(0, {'tabRenderer': {'selected': False, 'content': unrelated}})
                elif area == 'sidebar':
                    browse['secondaryContents'] = {'shelfRenderer': {'content': unrelated}}
                else:
                    channel['channelRenderer']['menu'] = {'menuRenderer': unrelated}
                session = self.youtube_session(page)
                session.ddm_follow_progress = Mock()
                session.post = Mock(return_value=response(self.appended(self.channel('a'), self.channel('b'))))
                rooms = web.youtube_follows(session, lambda: False)
                self.assertEqual([room['uname'] for room in rooms], ['a', 'b'])
                self.assertEqual([call.args[0] for call in session.ddm_follow_progress.call_args_list], [1, 2])
                session.post.assert_called_once()
                self.assertEqual(session.post.call_args.kwargs['json']['continuation'], 'next')

    def test_youtube_does_not_follow_unrelated_commands_at_end_of_list(self):
        channel = self.channel('a')
        channel['channelRenderer']['menu'] = {'continuationCommand': {'token': 'menu'}}
        shelf = {'shelfRenderer': {'content': {'expandedShelfContentsRenderer': {'items': [channel]}}}}
        page = self.subscription_page(shelf)
        page['contents']['twoColumnBrowseResultsRenderer']['secondaryContents'] = {'items': [self.channel('z')]}
        session = self.youtube_session(page)
        session.post = Mock(side_effect=AssertionError('Unexpected page request'))
        self.assertEqual([room['uname'] for room in web.youtube_follows(session, lambda: False)], ['a'])
        session.post.assert_not_called()

    def test_youtube_scopes_follow_up_pages_and_coalesces_identical_cursors(self):
        session = self.youtube_session(self.subscription_page(
            self.channel('a'), self.continuation('one'), self.continuation('one')))
        second = self.appended(self.channel('b'), self.continuation('two'))
        second['frameworkUpdates'] = {'items': [self.channel('z'), self.continuation('unrelated')]}
        session.post = Mock(side_effect=[response(second), response(self.appended(self.channel('c')))])
        rooms = web.youtube_follows(session, lambda: False)
        self.assertEqual([room['uname'] for room in rooms], ['a', 'b', 'c'])
        self.assertEqual([call.kwargs['json']['continuation'] for call in session.post.call_args_list],
                         ['one', 'two'])

    def test_youtube_single_feed_and_empty_end_of_pagination(self):
        page = self.subscription_page(self.channel('a'), self.continuation('one'))
        browse = page['contents'].pop('twoColumnBrowseResultsRenderer')
        del browse['tabs'][0]['tabRenderer']['selected']
        page['contents']['singleColumnBrowseResultsRenderer'] = browse
        page['onResponseReceivedActions'] = [{'notificationAction': {}}]
        session = self.youtube_session(page)
        session.post = Mock(return_value=response(self.appended()))
        self.assertEqual([room['uname'] for room in web.youtube_follows(session, lambda: False)], ['a'])
        session.post.assert_called_once()

    def test_youtube_pagination_item_uses_its_endpoint_only(self):
        marker = self.continuation('next')
        marker['continuationItemRenderer']['menu'] = {'continuationCommand': {'token': 'unrelated'}}
        session = self.youtube_session(self.subscription_page(self.channel('a'), marker))
        second = {'onResponseReceivedEndpoints': [{'appendContinuationItemsAction': {
            'continuationItems': [self.channel('b')]}}]}
        session.post = Mock(return_value=response(second))
        self.assertEqual([room['uname'] for room in web.youtube_follows(session, lambda: False)], ['a', 'b'])
        session.post.assert_called_once()
        self.assertEqual(session.post.call_args.kwargs['json']['continuation'], 'next')

    def test_youtube_endpoint_and_explicit_button_commands(self):
        for marker in (
            {'continuationEndpoint': {'continuationCommand': {'token': 'next'},
                                      'menu': {'continuationCommand': {'token': 'other'}}}},
            {'continuationEndpoint': {'clickTrackingParams': 'fixture'},
             'button': {'buttonRenderer': {'command': {'continuationCommand': {'token': 'next'}}}}},
            {'button': {'buttonRenderer': {'command': {'commandExecutorCommand': {'commands': [
                {'continuationCommand': {'token': 'next'}}]}}}}},
        ):
            with self.subTest(marker=marker):
                session = self.youtube_session(self.subscription_page(
                    self.channel('a'), {'continuationItemRenderer': marker}))
                session.post = Mock(return_value=response(self.appended(self.channel('b'))))
                rooms = web.youtube_follows(session, lambda: False)
                self.assertEqual([r['uname'] for r in rooms], ['a', 'b'])
                session.post.assert_called_once()
                self.assertEqual(session.post.call_args.kwargs['json']['continuation'], 'next')

    def targeted_page(self):
        page = self.subscription_page(self.channel('a'), self.continuation('first'))
        tab = page['contents']['twoColumnBrowseResultsRenderer']['tabs'][0]['tabRenderer']
        sections = tab['content']['sectionListRenderer']['contents']
        sections[0]['itemSectionRenderer']['targetId'] = 'feed'
        return page, sections

    def test_youtube_ignores_another_sections_marker_without_channels(self):
        page, sections = self.targeted_page()
        sections.insert(0, {'itemSectionRenderer': {'targetId': 'other', 'contents': [self.continuation('wrong')]}})
        session = self.youtube_session(page)
        session.post = Mock(return_value=response(self.appended(self.channel('b'))))
        self.assertEqual(len(web.youtube_follows(session, lambda: False)), 2)
        self.assertEqual(session.post.call_args.kwargs['json']['continuation'], 'first')

    def test_youtube_targeted_append_reload_and_empty_final_batch(self):
        for final in ([], [self.channel('c')]):
            with self.subTest(empty=not final):
                page, _ = self.targeted_page()
                session = self.youtube_session(page)
                second = {'onResponseReceivedActions': [
                    {'appendContinuationItemsAction': {'targetId': 'other', 'continuationItems': [
                        self.channel('z'), self.continuation('bad')]}},
                    {'appendContinuationItemsAction': {'targetId': 'feed', 'continuationItems': [
                        self.channel('b'), self.continuation('second')]}}]}
                third = {'onResponseReceivedCommands': [
                    {'reloadContinuationItemsCommand': {'targetId': 'feed', 'continuationItems': final}},
                    {'appendContinuationItemsAction': {'targetId': 'other', 'continuationItems': [self.channel('z')]}}]}
                session.post = Mock(side_effect=[response(second), response(third)])
                rooms = web.youtube_follows(session, lambda: False)
                self.assertEqual([r['uname'] for r in rooms], ['a', 'b'] + (['c'] if final else []))
                self.assertEqual([call.kwargs['json']['continuation'] for call in session.post.call_args_list],
                                 ['first', 'second'])

    def test_youtube_unmatched_or_ambiguous_updates_never_finish_partial_list(self):
        for targets in (['other'], ['left', 'right']):
            with self.subTest(targets=targets):
                page = self.targeted_page()[0] if len(targets) == 1 else self.subscription_page(
                    self.channel('a'), self.continuation('first'))
                session = self.youtube_session(page)
                session.post = Mock(return_value=response({'onResponseReceivedEndpoints': [
                    {'appendContinuationItemsAction': {'targetId': target, 'continuationItems': [self.channel('z')]}}
                    for target in targets]}))
                with self.assertRaisesRegex(RuntimeError, 'YT2-列表') as caught:
                    web.youtube_follows(session, lambda: False)
                self.assertIn('第2页', str(caught.exception))
                self.assertIn('已读1个频道', str(caught.exception))
                session.post.assert_called_once()

    def test_youtube_view_model_and_conflicting_button_commands(self):
        command = {'continuationCommand': {'token': 'next'}}
        button = {'buttonViewModel': {'onTap': {'innertubeCommand': command}}}
        marker = {'continuationItemRenderer': {'button': button}}
        session = self.youtube_session(self.subscription_page(self.channel('a'), marker))
        session.post = Mock(return_value=response(self.appended(self.channel('b'))))
        self.assertEqual(len(web.youtube_follows(session, lambda: False)), 2)
        session.post.assert_called_once()
        marker['continuationItemRenderer']['button'] = {'buttonRenderer': {
            'command': command, 'serviceEndpoint': {'continuationCommand': {'token': 'other'}}}}
        session = self.youtube_session(self.subscription_page(self.channel('a'), marker))
        session.post = Mock()
        with self.assertRaisesRegex(RuntimeError, 'YT2-冲突'):
            web.youtube_follows(session, lambda: False)
        session.post.assert_not_called()

    def test_youtube_legacy_next_page_is_not_a_terminal_page(self):
        session = self.youtube_session(self.subscription_page(self.channel('a'), self.continuation('one')))
        old = {'itemSectionContinuation': {'contents': [self.channel('b')], 'continuations': [
            {'nextContinuationData': {'continuation': 'two'}}]}}
        session.post = Mock(side_effect=[response({'continuationContents': old}), response(self.appended(self.channel('c')))])
        self.assertEqual([r['uname'] for r in web.youtube_follows(session, lambda: False)], ['a', 'b', 'c'])
        self.assertEqual(session.post.call_args_list[1].kwargs['json']['continuation'], 'two')
        old['itemSectionContinuation']['continuations'] = [{'unknown': 'value'}]
        session.post = Mock(return_value=response({'continuationContents': old}))
        with self.assertRaisesRegex(RuntimeError, 'YT2-结构'):
            web.youtube_follows(session, lambda: False)

    def test_youtube_cannot_switch_list_via_nested_sections(self):
        other = {'itemSectionRenderer': {'targetId': 'other', 'contents': [self.channel('z')]}}
        for area in ('first', 'marker', 'nested', 'contents'):
            with self.subTest(area=area):
                page, sections = self.targeted_page()
                if area == 'first':
                    sections.append(other)
                elif area == 'marker':
                    token = sections[0]['itemSectionRenderer']['contents'].pop()
                    sections.append({'itemSectionRenderer': {'targetId': 'other', 'contents': [token]}})
                session = self.youtube_session(page)
                second = self.appended(other) if area == 'nested' else {'contents': [other]}
                session.post = Mock(return_value=response(second))
                with self.assertRaisesRegex(RuntimeError, 'YT2-列表'):
                    web.youtube_follows(session, lambda: False)
                self.assertEqual(session.post.call_count, int(area in ('nested', 'contents')))

    def test_youtube_diagnostics_do_not_expose_page_data(self):
        private = 'fixture-private-token'
        for reason, markers in (
            ('缺失', [{'continuationItemRenderer': {'button': {'menu': self.continuation(private)}}}]),
            ('无效', [self.continuation([private])]),
            ('冲突', [self.continuation(private), self.continuation('other')]),
            ('重复', [self.continuation(private)]),
        ):
            with self.subTest(reason=reason):
                session = self.youtube_session(self.subscription_page(self.channel('a'), *markers))
                session.post = Mock(return_value=response(self.appended(self.channel('b'), self.continuation(private))))
                with self.assertRaisesRegex(RuntimeError, 'YT2-' + reason) as caught:
                    web.youtube_follows(session, lambda: False)
                message = str(caught.exception)
                count = 2 if reason == '重复' else 1
                self.assertIn(f'第{count}页', message)
                self.assertIn(f'已读{count}个频道', message)
                self.assertEqual(session.post.call_count, count - 1)
                for text in (private, 'fixture-cookie', 'fixture-internal-identity', 'UC' + 'a' * 22):
                    self.assertNotIn(text, message)

    def test_youtube_rejects_ambiguous_invalid_and_cyclic_list_cursors(self):
        for tokens in (['one', 'two'], [42], [{'id': 1}], [['next']], [None], [''], ['   ']):
            with self.subTest(tokens=tokens):
                page = self.subscription_page(self.channel('a'), *(self.continuation(t) for t in tokens))
                session = self.youtube_session(page)
                session.post = Mock(side_effect=AssertionError('Unexpected page request'))
                with self.assertRaisesRegex(RuntimeError, '分页没有前进'):
                    web.youtube_follows(session, lambda: False)
                session.post.assert_not_called()
        session = self.youtube_session(self.subscription_page(self.channel('a'), self.continuation('one')))
        session.post = Mock(side_effect=[response(self.appended(self.channel('b'), self.continuation('two'))),
                                         response(self.appended(self.channel('c'), self.continuation('one')))])
        with self.assertRaisesRegex(RuntimeError, '分页没有前进.*YT2-循环.*第3页.*已读3个频道'):
            web.youtube_follows(session, lambda: False)
        self.assertEqual(session.post.call_count, 2)

    @patch('time.sleep')
    def test_youtube_failed_or_unknown_next_page_never_returns_partial_channels(self, sleep):
        failures = [(response({}, 503), requests.HTTPError),
                    (response({'unknown': {}}), RuntimeError),
                    (response({'contents': []}), RuntimeError),
                    (response({'onResponseReceivedActions': 1}), RuntimeError)]
        for reply, error in failures:
            with self.subTest(error=error):
                session = self.youtube_session(self.subscription_page(self.channel('a'), self.continuation('next')))
                session.post = Mock(return_value=reply)
                with self.assertRaises(error) as caught:
                    web.youtube_follows(session, lambda: False)
                if error is RuntimeError:
                    self.assertRegex(str(caught.exception), 'YT2-未识别.*第2页.*已读1个频道')
                self.assertEqual(session.post.call_count, 3 if error is requests.HTTPError else 1)

    def test_youtube_never_guesses_between_unselected_lists(self):
        page = self.subscription_page(self.channel('a'))
        tabs = page['contents']['twoColumnBrowseResultsRenderer']['tabs']
        del tabs[0]['tabRenderer']['selected']
        tabs.append({'tabRenderer': {'content': {'items': [self.channel('b')]}}})
        session = self.youtube_session(page)
        with self.assertRaisesRegex(RuntimeError, '未识别'):
            web.youtube_follows(session, lambda: False)

    def test_youtube_empty_and_unrecognized_are_distinct(self):
        session = self.youtube_session({'contents': {'messageRenderer': {'text': {'simpleText': 'empty'}}}})
        self.assertEqual(web.youtube_follows(session, lambda: False), [])
        session = self.youtube_session({'contents': {}})
        with self.assertRaisesRegex(RuntimeError, '未识别'):
            web.youtube_follows(session, lambda: False)

    def test_youtube_signed_out_and_stalled_cursor(self):
        session = self.youtube_session({}, logged=False)
        with self.assertRaises(api.LoginRequiredError):
            web.youtube_follows(session, lambda: False)
        session = self.youtube_session({'contents': {'items': [self.channel('a'), self.continuation('same')]}})
        session.post = Mock(return_value=response({'items': [self.channel('b'), self.continuation('same')]}))
        with self.assertRaisesRegex(RuntimeError, '分页没有前进'):
            web.youtube_follows(session, lambda: False)

    def test_cancellation_never_publishes_partial_list(self):
        session = self.youtube_session({'contents': {'items': [self.channel('a'), self.continuation('next')]}})
        session.ddm_follow_progress = lambda _count: setattr(session, 'stopped', True)
        session.post = Mock(return_value=response({'items': [self.channel('b')]}))
        self.assertEqual(web.youtube_follows(session, lambda: getattr(session, 'stopped', False)), [])
        session.post.assert_not_called()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--host', type=Path, required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.host.resolve()))
    from ddm import plugins as api
    path = Path(__file__).resolve().parents[1] / 'plugins/global_live/plugin.py'
    spec = importlib.util.spec_from_file_location('global_web_test', path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    import importlib
    web = importlib.import_module(spec.name + ".web_accounts")
    unittest.main(argv=[sys.argv[0]])
