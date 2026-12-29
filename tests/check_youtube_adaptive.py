"""YouTube quality, segment reads and automatic playback with synthetic sessions only."""
import argparse
from collections import deque
from hashlib import sha256
import importlib
import io
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
import types
import unittest
from unittest.mock import MagicMock, Mock, patch

parser = argparse.ArgumentParser()
parser.add_argument('--host', type=Path, required=True)
args, remaining = parser.parse_known_args()
sys.path.insert(0, str(args.host.resolve()))
os.environ['DDM_NO_SAVE'] = '1'
ROOT = Path(__file__).resolve().parents[1]
package = types.ModuleType('youtube_fixture')
package.__path__ = [str(ROOT / 'plugins/youtube_live'), str(ROOT / 'plugins/global_live')]
sys.modules[package.__name__] = package
playback = importlib.import_module('youtube_fixture.youtube_playback')
adaptive = importlib.import_module('youtube_fixture.youtube_adaptive')
tools = importlib.import_module('youtube_fixture.youtube_tools')
runtime = importlib.import_module('youtube_fixture.youtube_runtime')


def media(itag=308):
    return f'https://rr1.googlevideo.com/videoplayback?itag={itag}&token=fixture'


def formats():
    return {'formats': [
        dict(format_id='308', url=media(), height=1440, fps=60, tbr=8000,
             vcodec='vp9', acodec='none', protocol='http_dash_segments_generator', target_duration=2),
        dict(format_id='298', url=media(298), height=720, fps=60, tbr=2000,
             vcodec='avc1.4d', acodec='none', protocol='https'),
        dict(format_id='140', url=media(140), vcodec='none', acodec='mp4a.40.2',
             tbr=128, protocol='https')]}


class AccountPlaybackTests(unittest.TestCase):
    room = 'youtube:dklfSqHUu4c'

    def setUp(self):
        self.ctx = Mock()
        self.ctx.retain_media_source.return_value = 'local'
        self.p = playback.YouTubePlayback(self.ctx)
        self.grant = self.ctx.youtube_playback_access.return_value
        self.grant.valid.return_value = True
        for attr, result in [('ensure_runtime', 'runtime'), ('request_proxy', ''), ('AdaptiveReader', Mock()),
                             ('extract_live', formats())]:
            replacement = patch.object(playback, attr, return_value=result)
            setattr(self, attr, replacement.start())
            self.addCleanup(replacement.stop)

    def test_auto_account_preview_anonymous_and_logout(self):
        self.assertEqual(self.p.playback_status(self.room), dict(mode='unknown', stage='unknown'))
        self.p.play_url(self.room)
        self.ctx.request_youtube_playback.assert_not_called()
        self.assertIs(self.extract_live.call_args.kwargs['access'], self.grant)
        self.assertEqual(self.p.playback_status(self.room), dict(mode='account', stage='ready'))
        factory = self.ctx.retain_media_source.call_args.args[0]
        self.p.play_url(self.room, preview=True)
        self.assertIsNone(self.extract_live.call_args.kwargs['access'])
        self.ctx.youtube_playback_access.assert_called_once_with(self.room)
        self.assertEqual(self.p.playback_status(self.room), dict(mode='account', stage='ready'))
        self.p.play_url(self.room)
        self.assertEqual(self.extract_live.call_count, 2)
        self.p.play_url('youtube:abcdefghijk')
        self.assertIs(self.extract_live.call_args.kwargs['access'], self.grant)
        self.grant.valid.return_value = False
        self.ctx.youtube_playback_access.return_value = None
        with self.assertRaises(tools.YouTubeMediaError):
            factory(lambda: False)
        self.p.play_url(self.room)
        self.assertIsNone(self.extract_live.call_args.kwargs['access'])
        self.assertEqual(self.p.playback_status(self.room), dict(mode='anonymous', stage='ready'))

    def test_forced_reload_bypasses_only_target_cache_and_preserves_reader(self):
        other = 'youtube:abcdefghijk'
        self.p.play_url(self.room)
        current = self.ctx.retain_media_source.call_args.args[0]
        self.p.play_url(other)
        self.p.invalidate_playback_cache(self.room)
        self.p.play_url(other)
        self.assertEqual(self.extract_live.call_count, 2)
        self.p.play_url(self.room)
        self.assertEqual(self.extract_live.call_count, 3)
        self.assertIs(self.extract_live.call_args.kwargs['access'], self.grant)
        current(lambda: False)

    def test_refresh_after_verification_cannot_retry_before_a_fresh_login(self):
        self.extract_live.side_effect = tools.YouTubeVerificationRequired('需要验证')
        with self.assertRaises(tools.YouTubeVerificationRequired):
            self.p.play_url(self.room)
        self.p.invalidate_playback_cache(self.room)
        self.extract_live.side_effect = None
        with self.assertRaises(tools.YouTubeVerificationRequired):
            self.p.play_url(self.room)
        self.assertEqual(self.extract_live.call_count, 1)
        self.grant.valid.return_value = False
        new = self.ctx.youtube_playback_access.return_value = Mock()
        self.p.play_url(self.room)
        self.assertIs(self.extract_live.call_args.kwargs['access'], new)
        self.assertEqual(self.p.playback_status(self.room), dict(mode='account', stage='ready'))

    def test_legacy_hls_only_never_queries_web_identity_or_claims_account_mode(self):
        self.ctx.retain_media_source = None
        with patch.object(self.p, '_hls_play_url', return_value='legacy'):
            self.assertEqual(self.p.play_url(self.room), 'legacy')
        self.ctx.youtube_playback_access.assert_not_called()
        self.assertEqual(self.p.playback_status(self.room), dict(mode='anonymous', stage='ready'))

    def test_anonymous_old_host_or_missing_login_then_automatic_sign_in(self):
        self.ctx.youtube_playback_access = None
        self.p.play_url(self.room)
        self.assertIsNone(self.extract_live.call_args.kwargs['access'])
        self.ctx.request_youtube_playback.assert_not_called()
        self.ctx.youtube_playback_access = Mock(return_value=None)
        self.p.play_url(self.room)
        self.assertEqual(self.extract_live.call_count, 1)
        self.ctx.youtube_playback_access.return_value = self.grant
        self.p.play_url(self.room)
        self.assertIs(self.extract_live.call_args.kwargs['access'], self.grant)
        self.assertEqual(self.extract_live.call_count, 2)

    def test_cancelled_request_never_queries_login_or_opens_a_stream(self):
        with self.assertRaises(tools.YouTubeMediaError):
            self.p.play_url(self.room, cancelled=lambda: True)
        self.ctx.youtube_playback_access.assert_not_called()
        self.extract_live.assert_not_called()

    def test_diagnostic_is_sanitized_and_failure_does_not_downgrade(self):
        def fail(*args, **kwargs):
            self.assertEqual(self.p.playback_status(self.room), dict(mode='account', stage='resolving'))
            raise tools.YouTubeMediaError('private URL fixture')
        self.extract_live.side_effect = fail
        with patch.object(self.p, '_hls_play_url') as legacy, self.assertRaises(tools.YouTubeMediaError):
            self.p.play_url(self.room)
        legacy.assert_not_called()
        self.assertEqual(self.p.playback_status(self.room), dict(mode='account', stage='failed'))

    def test_login_changed_mid_lookup_and_access_denied_never_silently_retry(self):
        def change(*args, **kwargs):
            self.grant.valid.return_value = False
            return formats()
        self.extract_live.side_effect = change
        with patch.object(self.p, '_hls_play_url') as legacy, self.assertRaises(tools.YouTubeMediaError):
            self.p.play_url(self.room)
        legacy.assert_not_called()
        self.ctx.retain_media_source.assert_not_called()
        self.extract_live.side_effect = None
        self.p.play_url(self.room)
        self.assertIsNone(self.extract_live.call_args.kwargs.get('access'))

    def test_verification_failure_revokes_room_without_expiring_subscriptions(self):
        self.extract_live.side_effect = tools.YouTubeVerificationRequired('需要验证')
        with self.assertRaises(tools.YouTubeMediaError) as rejected:
            self.p.play_url(self.room)
        self.assertIn('验证', rejected.exception.user_message)
        self.assertEqual(self.p.playback_status(self.room), dict(mode='account', stage='verification_required'))
        self.extract_live.side_effect = None
        with self.assertRaises(tools.YouTubeVerificationRequired):
            self.p.play_url(self.room)
        self.assertEqual(self.extract_live.call_count, 1)
        self.p.play_url('youtube:abcdefghijk')
        self.assertIs(self.extract_live.call_args.kwargs['access'], self.grant)
        self.grant.valid.return_value = False
        self.ctx.youtube_playback_access.return_value = None
        self.p.play_url(self.room)
        self.assertIsNone(self.extract_live.call_args.kwargs['access'])
        self.assertIn('连接失败', tools.failure_message(
            'Deprecated Feature: Passing cookies as a header\nERROR: timed out', signed_in=True))

    def test_expired_access_discards_buffers(self):
        response = Mock(status_code=200, headers={'X-Head-Seqnum': '40'})
        def chunks():
            yield b'first'
            self.grant.valid.return_value = False
            yield b'second'
        response.iter_content.return_value = chunks()
        session = MagicMock()
        session.get.return_value.__enter__.return_value = response
        track = adaptive.Track(media(), 41, 2, '', threading.Event(), deque(), session=session,
                               permitted=self.grant.valid)
        with self.assertRaises(tools.YouTubeMediaError):
            track.read()
        track._buffer = b'pending'
        self.assertEqual(track.read(), b'')
        track.close()

    def test_account_input_validates_runtime_and_rejects_multiline(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in runtime.TOOLS:
                (root / name).write_bytes(b'changed')
            with patch.object(tools.subprocess, 'Popen') as start, self.assertRaisesRegex(
                    tools.YouTubeMediaError, '校验失败'):
                tools.extract_live(root, 'https://www.youtube.com/watch?v=aaaaaaaaaaa', '',
                                   lambda: False, access=self.grant)
            start.assert_not_called()
            self.grant.cookies.assert_not_called()
            self.grant.cookies.return_value = {'DdmDemo': 'text\n--version'}
            with self.assertRaises(tools.YouTubeVerificationRequired):
                tools._account_input(self.grant)

    def test_old_result_cannot_replace_a_new_login_or_its_status(self):
        new_grant = Mock()
        def deny(*args, **kwargs):
            self.grant.valid.return_value = False
            self.ctx.youtube_playback_access.return_value = new_grant
            self.extract_live.side_effect = None
            self.p.play_url(self.room)
            raise tools.YouTubeVerificationRequired('expired result')
        self.extract_live.side_effect = deny
        with self.assertRaises(tools.YouTubeVerificationRequired):
            self.p.play_url(self.room)
        self.assertIs(self.p._room_access(self.room), new_grant)
        self.assertEqual(self.p.playback_status(self.room), dict(mode='account', stage='ready'))

    def test_private_input_is_scoped_not_logged_or_persisted(self):
        self.grant.cookies.return_value = {'DdmDemo': 'synthetic-secret'}
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for filename in ('yt-dlp.exe', 'node.exe'):
                (root / filename).write_bytes(b'fake')
            process = Mock(returncode=1)
            process.communicate.return_value = (b'', b'Sign in! synthetic-secret')
            with patch.object(tools.subprocess, 'Popen', return_value=process) as start, \
                 patch.object(tools, 'verify_account_runtime') as verify:
                with self.assertRaises(tools.YouTubeMediaError):
                    tools.extract_live(root, 'https://www.youtube.com.evil/watch?v=aaaaaaaaaaa', '',
                                       lambda: False, access=self.grant)
                start.assert_not_called()
                with self.assertRaisesRegex(tools.YouTubeMediaError, '验证') as failure:
                    tools.extract_live(root, 'https://www.youtube.com/watch?v=aaaaaaaaaaa', '',
                                       lambda: False, access=self.grant)
                verify.assert_called_once()
                self.assertNotIn('synthetic-secret', str(failure.exception))
                self.assertNotIn('synthetic-secret', str(start.call_args))
                self.assertIn(b'synthetic-secret', process.communicate.call_args.kwargs['input'])
                command = start.call_args.args[0]
                self.assertIn('--no-plugin-dirs', command)
                for opt in ('--plugin-dirs', '--cookies-from-browser', '--impersonate'):
                    self.assertNotIn(opt, command)
                self.assertEqual(len(list(root.iterdir())), 2)


class QualityTests(unittest.TestCase):
    def test_real_layout_exposes_1440p60_with_audio_and_bandwidth(self):
        options = playback.quality_formats(formats())
        self.assertEqual([f['label'] for f in options], ['1440p60', '720p60'])
        self.assertEqual(options[0]['qn'], 10000)
        self.assertEqual(options[0]['bandwidth'], 8128000)
        self.assertEqual(options[0]['audio'], media(140))

    def test_missing_audio_never_advertises_unplayable_2k(self):
        info = formats()
        info['formats'].pop()
        self.assertEqual(playback.quality_formats(info), [])

    def test_foreign_and_invalid_urls_are_rejected(self):
        for url in ('http://rr.googlevideo.com/videoplayback', 'https://googlevideo.com.evil/videoplayback',
                    'https://user:password@rr.googlevideo.com/videoplayback',
                    'https://rr.googlevideo.com:444/videoplayback', 'https://rr.googlevideo.com/other'):
            with self.subTest(url=url), self.assertRaises((ValueError, OSError)):
                adaptive.media_url(url)

    def test_duplicate_resolution_prefers_vp9_and_qn_remains_stable(self):
        info = formats()
        alternative = dict(info['formats'][0], vcodec='avc1.4d', tbr=10000)
        info['formats'].insert(0, alternative)
        options = playback.quality_formats(info)
        self.assertEqual(len(options), 2)
        self.assertIn('VP9', options[0]['desc'])
        self.assertEqual(options[1]['qn'], playback.quality_formats(formats())[1]['qn'])

    def test_select_auto_and_preview_lowest_manual_2k_and_cancel(self):
        for quality, preview, expected in ((10000, False, 10000),
                (playback.AUTO_QUALITY, False, None), (10000, True, None)):
            context, reader = Mock(), Mock()
            context.retain_media_source.return_value = 'http://127.0.0.1/media/fixture'
            provider = playback.YouTubePlayback(context)
            with patch.object(playback, 'ensure_runtime'), patch.object(playback, 'extract_live', return_value=formats()), \
                 patch.object(playback, 'request_proxy', return_value=''), patch.object(playback, 'AdaptiveReader', return_value=reader):
                result = provider.play_url('youtube:dklfSqHUu4c', quality, preview=preview)
            self.assertEqual(result[1], expected or playback.quality_formats(formats())[-1]['qn'])
            context.retain_media_source.assert_called_once()

    def test_premiere_target_for_adaptive_and_fallback_expires_on_change(self):
        provider = playback.YouTubePlayback(Mock(youtube_playback_access=None))
        room = 'youtube:UC' + 'a' * 22
        target = 'youtube:AbCd_123-45'
        original = provider.room_url(room)
        with patch.object(playback, 'ensure_runtime'), patch.object(playback, 'extract_live', return_value=formats()) as extract, \
                patch.object(playback, 'request_proxy', return_value=''), patch.object(playback, 'AdaptiveReader'), \
                patch.object(playback.YouTubePlatform, 'play_url', autospec=True, side_effect=self.legacy_stream) as legacy:
            provider.play_url(room)
            provider._premieres[room] = target
            provider.play_url(room)
            self.assertEqual(extract.call_args.args[1], 'https://www.youtube.com/watch?v=AbCd_123-45')
            provider._hls_play_url(room)
            self.assertEqual(legacy.call_args.args[1], target)
            del provider._premieres[room]
            provider.play_url(room)
            self.assertEqual(extract.call_args.args[1], original)
            self.assertEqual(extract.call_count, 3)

    def test_failed_reader_invalidates_short_metadata_cache(self):
        provider = playback.YouTubePlayback(Mock(youtube_playback_access=None))
        with patch.object(playback, 'ensure_runtime'), patch.object(playback, 'extract_live', return_value=formats()), \
             patch.object(playback, 'request_proxy', return_value=''), patch.object(playback, 'AdaptiveReader', side_effect=OSError('expired')):
            with self.assertRaises(OSError):
                provider.play_url('youtube:dklfSqHUu4c')
        self.assertFalse(provider._metadata)

    def test_first_open_can_keep_hls_but_manual_advertised_2k_never_silently_downgrades(self):
        provider = playback.YouTubePlayback(Mock(youtube_playback_access=None))
        legacy = ('https://fixture/live.m3u8', 10000, 'youtube', {})
        with patch.object(playback, 'ensure_runtime', side_effect=tools.YouTubeMediaError('network')), \
             patch.object(playback, 'request_proxy', return_value=''), \
             patch.object(playback.YouTubePlatform, 'play_url', return_value=legacy) as hls:
            self.assertEqual(provider.play_url('youtube:dklfSqHUu4c'), legacy)
            provider._qualities['youtube:dklfSqHUu4c'] = playback.quality_formats(formats())
            with self.assertRaises(tools.YouTubeMediaError):
                provider.play_url('youtube:dklfSqHUu4c', 10000)
            self.assertEqual(hls.call_count, 1)

    @staticmethod
    def legacy_stream(legacy, canonical, _quality=10000, *, preview=False):
        legacy._qualities[canonical] = [{'qn': 10000, 'label': '1080p60', 'desc': '1080p60'}]
        return 'https://fixture/live.m3u8', 10000, 'youtube', {}

    def test_hls_fallback_preserves_2k_and_reports_real_1080_qn(self):
        provider = playback.YouTubePlayback(Mock(youtube_playback_access=None))
        known = playback.quality_formats(formats())
        provider._qualities['youtube:dklfSqHUu4c'] = known
        with patch.object(playback.YouTubePlatform, 'play_url', autospec=True, side_effect=self.legacy_stream):
            result = provider._hls_play_url('youtube:dklfSqHUu4c', playback.AUTO_QUALITY)
        options = provider.room_quality_options('youtube:dklfSqHUu4c')
        self.assertIn('1440p60', [item['label'] for item in options])
        self.assertNotEqual(result[1], 10000)
        self.assertEqual(next(item['label'] for item in options if item['qn'] == result[1]), '1080p60')

    def test_4k_and_2k_survive_repeated_hls_fallback(self):
        room = 'youtube:dklfSqHUu4c'
        provider = playback.YouTubePlayback(Mock(youtube_playback_access=None))
        data = formats()
        data['formats'].append(dict(data['formats'][0], height=2160, url=media(315)))
        provider._qualities[room] = playback.quality_formats(data)
        with patch.object(playback.YouTubePlatform, 'play_url', autospec=True, side_effect=self.legacy_stream):
            first = provider._hls_play_url(room, playback.AUTO_QUALITY)
            catalogue = provider._qualities[room]
            second = provider._hls_play_url(room, playback.AUTO_QUALITY)
        self.assertIs(provider._qualities[room], catalogue)
        self.assertEqual(first[1], second[1])
        self.assertEqual([v['label'] for v in catalogue], ['2160p60', '1440p60', '720p60', '1080p60'])
        self.assertEqual(len({v['qn'] for v in catalogue}), 4)

    def test_missing_hls_selection_keeps_previous_catalogue(self):
        room = 'youtube:dklfSqHUu4c'
        provider = playback.YouTubePlayback(Mock(youtube_playback_access=None))
        known = playback.quality_formats(formats())
        provider._qualities[room] = known
        with patch.object(playback.YouTubePlatform, 'play_url', return_value=('fixture', 99, 'youtube', {})):
            with self.assertRaisesRegex(tools.YouTubeMediaError, '实际画质'):
                provider._hls_play_url(room, playback.AUTO_QUALITY)
        self.assertIs(provider._qualities[room], known)

    def test_hover_preview_never_overwrites_main_quality_catalogue(self):
        provider = playback.YouTubePlayback(Mock(youtube_playback_access=None))
        known = playback.quality_formats(formats())
        provider._qualities['youtube:dklfSqHUu4c'] = known
        with patch.object(playback.YouTubePlatform, 'play_url', autospec=True, side_effect=self.legacy_stream):
            provider.preview_url('youtube:dklfSqHUu4c')
        self.assertIs(provider._qualities['youtube:dklfSqHUu4c'], known)

    def test_adaptive_preview_does_not_publish_main_qualities(self):
        provider = playback.YouTubePlayback(Mock(youtube_playback_access=None))
        known = playback.quality_formats(formats())
        provider._qualities['youtube:dklfSqHUu4c'] = known
        with patch.object(playback, 'ensure_runtime'), patch.object(playback, 'extract_live', return_value=formats()), \
             patch.object(playback, 'request_proxy', return_value=''), patch.object(playback, 'AdaptiveReader', return_value=Mock()):
            provider._adaptive_play_url('youtube:dklfSqHUu4c', preview=True)
        self.assertIs(provider._qualities['youtube:dklfSqHUu4c'], known)

    def test_running_reader_expiry_refreshes_urls_without_losing_known_qualities(self):
        provider = playback.YouTubePlayback(Mock(youtube_playback_access=None))
        with patch.object(playback, 'ensure_runtime'), patch.object(playback, 'extract_live', return_value=formats()) as extract, \
             patch.object(playback, 'request_proxy', return_value=''), patch.object(playback, 'AdaptiveReader', return_value=Mock()) as reader:
            provider.play_url('youtube:dklfSqHUu4c')
            expired = reader.call_args.kwargs['invalidated']
            known = provider._qualities['youtube:dklfSqHUu4c']
            expired()
            self.assertFalse(provider._metadata)
            self.assertIs(provider._qualities['youtube:dklfSqHUu4c'], known)
            provider.play_url('youtube:dklfSqHUu4c')
            self.assertEqual(extract.call_count, 2)
            expired()  # A late old reader cannot invalidate the newer catalogue.
            self.assertTrue(provider._metadata)


class SegmentTests(unittest.TestCase):
    def track(self, response):
        session = MagicMock()
        session.get.return_value.__enter__.return_value = response
        return adaptive.Track(media(), 41, 2, 'http://proxy:7890', threading.Event(), deque(), session=session)

    def test_sequence_replaces_existing_parameter_only(self):
        url = adaptive.sequence_url(media() + '&sq=0&other=keep', 41)
        self.assertEqual(url.count('sq='), 1)
        self.assertIn('sq=41', url)
        self.assertIn('other=keep', url)

    def test_stream_preserves_partial_read_and_advances_sequence(self):
        response = Mock(status_code=200, headers={'X-Head-Seqnum': '45'})
        response.iter_content.return_value = iter([b'abc', b'def'])
        track = self.track(response)
        self.assertEqual(track.read(2), b'ab')
        self.assertEqual(track.read(10), b'cdef')
        self.assertEqual(track.number, 42)
        self.assertFalse(track._session.trust_env)
        self.assertEqual(track._session.get.call_args.kwargs['proxies']['https'], 'http://proxy:7890')
        track.close()
        self.assertEqual(track.read(), b'')

    def test_expired_and_missing_sequence_fail_without_leaking_url(self):
        for status, headers in ((403, {}), (200, {})):
            track = self.track(Mock(status_code=status, headers=headers))
            with self.assertRaises(OSError) as error:
                track.read(1)
            self.assertNotIn('token', str(error.exception))
            track.close()

    def test_expired_track_notifies_source_owner(self):
        track = self.track(Mock(status_code=403, headers={}))
        track._invalidated = Mock()
        with self.assertRaises(OSError):
            track.read(1)
        track._invalidated.assert_called_once()
        track.close()

    def test_head_probe_tolerates_missing_initial_segment(self):
        for status in (200, 404):
            response = Mock(status_code=status, headers={'X-Head-Seqnum': '99'})
            track = self.track(response)
            self.assertEqual(track._segment(0, probe=True), (99, b''))
            response.iter_content.assert_not_called()
            track.close()

    def test_stopped_request_does_not_access_network(self):
        track = self.track(Mock())
        track._stop.set()
        self.assertEqual(track.read(), b'')
        track._session.get.assert_not_called()
        track.close()

    def test_future_segment_waits_for_publication(self):
        track = self.track(Mock())
        track.duration = .001
        future = Mock(status_code=404, headers={'X-Head-Seqnum': '40'})
        ready = Mock(status_code=200, headers={'X-Head-Seqnum': '41'})
        ready.iter_content.return_value = iter([b'published'])
        track._session.get.return_value.__enter__.side_effect = [future, ready]
        self.assertEqual(track.read(), b'published')
        self.assertEqual(track._session.get.call_count, 2)
        track.close()

    def test_mux_starts_at_common_audio_and_video_head(self):
        video, audio, mux = Mock(), Mock(), Mock()
        video._segment.return_value = (105, b'')
        audio._segment.return_value = (100, b'')
        mux.open.return_value = mux
        mux.process.stdout.read1.return_value = b'matroska-header'
        with patch.object(adaptive, 'Track', side_effect=[video, audio]), \
             patch.object(adaptive, 'Muxer', return_value=mux):
            reader = adaptive.AdaptiveReader(media(), media(140), 2, '', 'ffmpeg')
        self.assertEqual(video.number, 98)
        self.assertEqual(audio.number, 98)
        reader.close()


class IsolationTests(unittest.TestCase):
    def test_mux_cleanup_needs_no_new_executor_during_process_shutdown(self):
        mux = adaptive.Muxer.__new__(adaptive.Muxer)
        mux.process = Mock()
        mux.process.poll.return_value = None
        stream, pipe, thread = Mock(), Mock(), Mock()
        mux.streams, mux.pipes, mux.pipe_threads = [stream], [pipe], [thread]
        with patch('concurrent.futures.ThreadPoolExecutor', side_effect=RuntimeError('interpreter shutdown')):
            mux.close()
        mux.process.kill.assert_called_once()
        mux.process.wait.assert_called_once()
        stream.close.assert_called_once()
        pipe.close.assert_called_once()
        thread.join.assert_called_once()
        self.assertTrue(mux.closed)

    def test_fixed_errors_hide_extractor_urls_and_do_not_offer_unused_login(self):
        text = tools.failure_message('Sign in to confirm not a bot: https://private/?token=secret')
        self.assertNotIn('secret', text)
        self.assertNotIn('网页登录', text)

    def test_provider_bundle_integrity_and_private_script_only(self):
        with TemporaryDirectory() as directory:
            runtime.unpack_provider(ROOT / 'plugins/youtube_live/youtube-provider.zip', Path(directory))
            scripts = Path(directory) / 'provider/plugins/script/yt_dlp_plugins/extractor'
            self.assertEqual({p.name for p in scripts.iterdir()}, {'getpot_bgutil.py', 'getpot_bgutil_script.py'})
            self.assertTrue((Path(directory) / 'provider/server/build/generate_once.js').is_file())

    @unittest.skipUnless(os.name == 'nt', 'The private runtime currently supports Windows')
    def test_updated_extractor_is_prepared_separately_from_the_ready_old_runtime(self):
        with TemporaryDirectory() as directory:
            base = Path(directory)
            previous = base / f'2026.10.26-node24.11.0-{runtime.PROVIDER_SHA256[:12]}'
            previous.mkdir()
            (previous / 'ready').touch()
            binaries = {'yt-dlp.exe': b'new extractor', 'node.exe': b'node runtime'}
            for name in binaries:
                (previous / name).write_bytes(b'previous runtime')
            pins = {name: (runtime.TOOLS[name][0], sha256(data).hexdigest()) for name, data in binaries.items()}
            responses = {url: MagicMock() for url, _ in pins.values()}
            for name, (url, _) in pins.items():
                responses[url].__enter__.return_value.iter_content.return_value = [binaries[name]]
            with patch.dict(runtime.TOOLS, pins), patch.object(runtime.requests, 'Session') as session, \
                    patch.object(runtime, 'unpack_provider'):
                http = session.return_value.__enter__.return_value
                http.get.side_effect = lambda url, **_kwargs: responses[url]
                current = runtime.ensure_runtime('', lambda: False, cache=base)
                self.assertEqual(runtime.ensure_runtime('', lambda: False, cache=base), current)
            self.assertEqual(current, base / f'{runtime.YT_DLP_VERSION}-node24.11.0-{runtime.PROVIDER_SHA256[:12]}')
            self.assertEqual(http.get.call_count, 2)
            self.assertEqual((current / 'yt-dlp.exe').read_bytes(), binaries['yt-dlp.exe'])
            self.assertEqual((previous / 'yt-dlp.exe').read_bytes(), b'previous runtime')

    def test_legacy_and_sibling_plugins_have_no_adaptive_modules(self):
        quality = importlib.import_module('youtube_fixture.youtube_quality')
        self.assertIs(playback.quality_formats, quality.quality_formats)
        self.assertNotIn('youtube_playback', (ROOT / 'plugins/global_live/plugin.py').read_text(encoding='utf-8'))
        for plugin_id in ('global_live', 'twitch_live', 'chzzk_live'):
            for name in ('youtube_adaptive.py', 'youtube_quality.py'):
                self.assertFalse((ROOT / 'plugins' / plugin_id / name).exists())


unittest.main(argv=[sys.argv[0], *remaining])
