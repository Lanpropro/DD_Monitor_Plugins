"""Startup receipts and classified input failures; no accounts or live media."""
import argparse
from contextlib import nullcontext
from importlib import import_module
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from types import SimpleNamespace
from unittest.mock import Mock, patch


def check(app, host, diagnostic, media, video):
    from ddm import media_sources
    from ddm.plugins import LoginRequiredError

    process_control = import_module(media.recording._ensure_job.__module__)
    secret = 'DO_NOT_LOG_PRIVATE_VALUE'
    address = 'https://private.invalid/live?token=' + secret
    trace = diagnostic.StreamAcquisition()
    with patch.object(diagnostic.time, 'perf_counter', return_value=10.):
        trace.begin(0)
    trace.quality(requested=250, actual=1004000)
    with patch.object(diagnostic.time, 'perf_counter', return_value=10.125):
        trace.mark('resolved')
    trace.mark('resolved')
    assert trace.snapshot()['milestones_ms']['resolved'] == 125.
    trace.phase('input_open')
    trace.error(RuntimeError('HTTP error 403 Forbidden ' + address + ' Cookie: ' + secret))
    trace.exited(1)
    trace.finish('error')
    first = trace.snapshot()
    assert first['requested_quality'] == 250 and first['actual_quality'] == 1004000
    assert first['error_phase'] == 'input_open' and first['ffmpeg_exit_code'] == 1
    assert first['error_codes'] == ['http_403']
    trace.begin(1)
    assert trace.snapshot()['previous_attempt']['error_codes'] == ['http_403']
    assert trace.snapshot()['previous_attempt']['actual_quality'] == 1004000
    assert 'requested_quality' not in trace.snapshot() and 'actual_quality' not in trace.snapshot()
    assert not trace.snapshot()['milestones_ms']
    with trace.lock:
        assert trace.snapshot() == {'busy': True}, 'GUI-independent snapshots must never wait on the writer'
    for status in range(400, 430):
        trace.stderr('HTTP/1.1 ' + str(status) + ' ' + address)
    assert len(trace.snapshot()['error_codes']) == 8
    for message, code in (
            ('Connection timed out', 'timeout'), ('Failed to resolve hostname', 'dns'),
            ('Connection reset by peer', 'connection'), ('TLS certificate verify failed', 'tls'),
            ('Invalid data found when processing input', 'invalid_data'), ('Unknown decoder h264', 'decoder'),
            ("Stream map '0:a:0' matches no streams", 'missing_audio'),
            ('Permission denied', 'permission'), ('Cannot allocate memory', 'memory')):
        assert code in diagnostic.stream_error_codes(message)
    assert diagnostic.stream_error_codes(address + ' Cookie: ' + secret) == []
    assert diagnostic.stream_error_codes('Failed to resolve https://ssl.invalid/private?token=' + secret) == ['dns']
    assert secret not in json.dumps(first) + json.dumps(trace.snapshot())

    # An official visitor ad may run for over a minute. Stop must reach the
    # provider during resolution; a definite end from the provider is terminal.
    tencent = SimpleNamespace(kind='tencent_video', room_info=lambda key: None,
                              room_quality_options=lambda key: [])
    guest = media.Decoder('tencent_video:123', {'quality': 0}, tencent)
    waiting, countdown, ad_sources, ended = [], [], [], []
    def observe_info(info):
        if 'ad_waiting' in info:
            waiting.append(info['ad_waiting'])
        if 'ad_remaining' in info:
            countdown.append(info['ad_remaining'])
        if 'ad_media' in info:
            ad_sources.append(info['ad_media'])
    guest.events.information.connect(observe_info)
    guest.events.playback_issue.connect(ended.append)
    class LiveEnded(RuntimeError):
        live_ended = True

    ad_source = {'url': address, 'position': 2.5}
    def guest_url(room, quality, *, cancelled, on_ad_wait, on_ad_remaining, on_ad_media):
        assert cancelled == guest.cancelled.is_set and not cancelled()
        on_ad_wait(True)
        on_ad_media(ad_source)
        for seconds in (24, 0, None):
            on_ad_remaining(seconds)
        raise LiveEnded('fixture ended')
    tencent.play_url = guest_url
    with patch.object(guest.cancelled, 'wait', side_effect=AssertionError('terminal room retried')), \
            patch.object(media.recording, 'ffmpeg_path', return_value='ffmpeg'):
        guest._run()
    assert waiting == [True, False] and ended == ['fixture ended']
    assert countdown == [24, 0, None] and ad_sources == [ad_source]
    assert guest.acquisition.snapshot()['phase'] == 'live_ended'
    def legacy_guest(room, quality, *, on_ad_wait):
        on_ad_wait(True)
        return address, 0, 'tencent_video'
    tencent.play_url = legacy_guest
    assert guest._resolve(1) == (address, {}) and waiting == [True, False, True, False]
    tencent.play_url = lambda room, quality: (address, 0, 'tencent_video')
    assert guest._resolve(0) == (address, {})

    # Ignore queued events from the previous decoder; a secondary's ad is
    # remembered for a main switch but must never cover the current picture.
    sources = import_module(media.__package__ + '.source_control')
    pictures = import_module(media.__package__ + '.picture_control')
    main = SimpleNamespace(room_id='main', ad_waiting=False, ad_remaining=None, ad_media=None, paused=False, playback_issue='')
    secondary = SimpleNamespace(room_id='peer', ad_waiting=False, ad_remaining=None, ad_media=None, paused=False, playback_issue='')
    badge = SimpleNamespace(ad_waiting=False, ad_remaining=None)
    tile = SimpleNamespace(spinner=badge, state_control=SimpleNamespace(
        set_ad_waiting=lambda active: setattr(badge, 'ad_waiting', active),
        set_ad_remaining=lambda seconds: setattr(badge, 'ad_remaining', seconds)), _status_detail='', _buffering=False)
    tile.set_buffering = lambda active: setattr(tile, '_buffering', active)
    viewer = SimpleNamespace(rows={'main': main, 'peer': secondary}, running=True, main=Mock(), picture=tile,
                             canvas=SimpleNamespace(waiting=False, update=lambda: None))
    viewer._valid = lambda row, worker: worker is guest
    viewer.main.currentData.return_value = 'main'
    viewer.sync_picture = lambda **kwargs: pictures._show_buffering(viewer, False)
    sources._information(viewer, main, object(), {'ad_waiting': True})
    sources._information(viewer, secondary, guest, {'ad_waiting': True})
    sources._information(viewer, secondary, guest, {'ad_remaining': 17})
    sources._information(viewer, secondary, guest, {'ad_media': ad_source})
    assert secondary.ad_remaining == 17 and secondary.ad_media == ad_source and badge.ad_remaining is None and not main.ad_waiting
    viewer.main.currentData.return_value = 'peer'
    viewer.sync_picture()
    assert badge.ad_waiting and tile._buffering and badge.ad_remaining == 17
    sources._information(viewer, secondary, object(), {'ad_remaining': 99})
    sources._information(viewer, secondary, object(), {'ad_media': None})
    assert secondary.ad_media == ad_source
    assert badge.ad_remaining == 17
    sources._information(viewer, secondary, guest, {'ad_remaining': None})
    assert badge.ad_waiting and badge.ad_remaining is None
    sources._information(viewer, secondary, guest, {'ad_remaining': 0})
    assert badge.ad_waiting and badge.ad_remaining == 0
    viewer.main.currentData.return_value = 'main'
    viewer.sync_picture()
    assert not badge.ad_waiting and not tile._buffering and badge.ad_remaining is None
    sources._information(viewer, secondary, guest, {'ad_waiting': False})
    sources._information(viewer, secondary, guest, {'ad_remaining': 9})
    sources._information(viewer, secondary, guest, {'ad_media': ad_source})
    assert not secondary.ad_waiting and secondary.ad_remaining is None and secondary.ad_media is None
    # Released hosts have only the boolean badge setter.
    del tile.state_control.set_ad_remaining
    sources._information(viewer, main, guest, {'ad_waiting': True})
    sources._information(viewer, main, guest, {'ad_remaining': 4})
    assert badge.ad_waiting and main.ad_remaining == 4
    sources._information(viewer, main, guest, {'ad_waiting': False})
    assert not badge.ad_waiting and main.ad_remaining is None

    # Feed the selected live row to the host Tile; never open the preview here.
    page = Mock(running=True, split_presentation=False)
    active = Mock(room_id='main', paused=False, decoder=SimpleNamespace(fps=30), ad_waiting=True, ad_media=ad_source)
    peer = Mock(room_id='peer', paused=False, decoder=SimpleNamespace(fps=30), ad_waiting=True,
                ad_media={'url': 'https://other.invalid/ad.mp4', 'position': 1})
    page.rows = {'main': active, 'peer': peer}
    page.picture.room = {'room_id': 'main'}
    page.main.currentData.return_value = 'main'
    pictures.sync_picture(page, refresh_metadata=False)
    page.picture.state_control.set_ad_media.assert_called_once_with(ad_source)
    page.picture.room = {'room_id': 'peer'}
    page.main.currentData.return_value = 'peer'
    pictures.sync_picture(page, refresh_metadata=False)
    page.picture.state_control.set_ad_media.assert_called_with(peer.ad_media)
    peer.ad_media = None
    pictures.sync_picture(page, refresh_metadata=False)
    page.picture.state_control.set_ad_media.assert_called_with(None)
    page.picture.state_control = SimpleNamespace()  # Old host without preview support
    pictures.sync_picture(page, refresh_metadata=False)

    # Empty reads do not count as first input; the callback runs exactly once.
    calls = []
    stream = video.StreamInput(io.BytesIO(b'abcd'), lambda: calls.append(True))
    assert stream.read(0) == b'' and not calls
    assert stream.read(2) == b'ab' and stream.read(2) == b'cd'
    assert stream.read(2) == b'' and calls == [True]

    decoder = media.Decoder('fixture', {'balanced_quality': True})
    decoder.events = SimpleNamespace(information=Mock(), state=Mock(), reset=Mock(), playback_issue=Mock())
    entered, release = threading.Event(), threading.Event()
    def play_url(*_args):
        entered.set()
        assert release.wait(3)
        return address, 20000, 0, {'Cookie': secret}
    platform = SimpleNamespace(kind='douyu', room_info=Mock(return_value=None), play_url=Mock(side_effect=play_url),
        room_quality_options=Mock(return_value=[{'qn': 20000, 'desc': '2K'}]))
    decoder.platform = platform
    decoder.acquisition.begin(0)
    resolved = []
    worker = threading.Thread(target=lambda: resolved.append(decoder._resolve(0)))
    try:
        worker.start()
        assert entered.wait(2)
        receipt = decoder.acquisition.snapshot()
        assert receipt['phase'] == 'play_url' and 'room_info_ready' in receipt['milestones_ms']
        assert receipt['requested_quality'] == 20000 and 'actual_quality' not in receipt
    finally:
        release.set()
        worker.join(3)
    assert not worker.is_alive() and resolved == [(address, {'Cookie': secret})]
    assert platform.play_url.call_count == 1 and platform.room_quality_options.call_count == 2
    assert 'play_url_ready' in decoder.acquisition.snapshot()['milestones_ms']
    assert decoder.acquisition.snapshot()['actual_quality'] == 20000
    assert decoder.acquisition.snapshot()['phase'] == 'quality_metadata'
    assert 'private.invalid' not in json.dumps(decoder.acquisition.snapshot())

    # The cached wall URL can still belong to a recording or a native player.
    wall_url = 'http://127.0.0.1:12345/media/wall'
    for kind in ('youtube', 'qie', 'tencent_video'):
        provider = SimpleNamespace(kind=kind, room_info=Mock(return_value=None),
            play_url=Mock(return_value=(address, 10000, kind)), room_quality_options=Mock(return_value=[]))
        independent = media.Decoder('fixture', {'url': wall_url, 'quality': 10000}, provider)
        assert independent._resolve(0) == (address, {})
        provider.play_url.assert_called_once_with('fixture', 10000)

    # Tencent discovers its actual guest-accessible tiers while resolving.
    # The initial highest-quality probe can legitimately return nothing.
    tiers = [{'qn': 1080, 'desc': '1080P'}, {'qn': 720, 'desc': '720P'}]
    tencent = SimpleNamespace(kind='tencent_video', room_info=Mock(return_value=None),
                              room_quality_options=Mock(side_effect=[[], tiers, tiers, tiers]),
                              play_url=Mock(side_effect=lambda room, qn: (address, 1080 if qn == 10000 else qn, 'tencent_video')))
    for requested in (10000, 720, 1080):
        worker = media.Decoder('fixture', {'quality': requested, 'highest_quality': requested == 10000}, tencent)
        updates = []
        worker.events.information.connect(updates.append)
        assert worker._resolve(0) == (address, {})
        assert updates[-1] == {'actual_quality': 1080 if requested == 10000 else requested, 'quality_options': tiers}
        tencent.play_url.assert_called_with('fixture', requested)

    # A retry after failure to get an address must preserve the failing phase.
    def resolve_failure(_attempt):
        decoder.acquisition.phase('play_url')
        raise RuntimeError('HTTP Error 403: ' + address)
    cancelled = SimpleNamespace(is_set=lambda: False, wait=lambda _seconds: True)
    with patch.object(decoder, '_resolve', side_effect=resolve_failure), \
            patch.object(decoder, '_capture') as capture, patch.object(decoder, 'cancelled', cancelled), \
            patch.object(media.recording, 'ffmpeg_path', return_value='ffmpeg'):
        decoder._run()
    capture.assert_not_called()
    assert "未取得当前清晰度的播放地址" in decoder.events.playback_issue.emit.call_args.args[0]
    failed = decoder.acquisition.snapshot()
    assert failed['outcome'] == 'error' and failed['error_phase'] == 'play_url'
    assert failed['error_codes'] == ['http_403'] and 'resolved' not in failed['milestones_ms']

    # Only the plugin's explicit UI message may replace the generic hint.
    # The following reconnect must still reach normal capture.
    public_error = RuntimeError(address)
    public_error.user_message = '  腾讯视频访客播放器连接超时。  '
    with patch.object(decoder, '_resolve', side_effect=[public_error, (address, {})]), \
            patch.object(decoder, '_capture', return_value='eof') as capture, \
            patch.object(decoder.cancelled, 'wait', side_effect=[False, True]) as retry, \
            patch.object(media.recording, 'ffmpeg_path', return_value='ffmpeg'):
        decoder._run()
    assert decoder.events.playback_issue.emit.call_args.args == ('腾讯视频访客播放器连接超时。',)
    assert [call.args for call in retry.call_args_list] == [(.5,), (1.,)]
    capture.assert_called_once()
    assert secret not in json.dumps(decoder.acquisition.snapshot())

    switched = media.Decoder('fixture', {'quality': 10000}, platform)
    switched.acquisition.select_quality(2000004, 2000004, 10000)
    login_error = LoginRequiredError(secret)
    wrapped = RuntimeError('provider error')
    wrapped.__cause__ = login_error
    attempts = []
    issues = []
    switched.events.playback_issue.connect(issues.append)

    def wait_for_retry(seconds):
        attempts.append(switched.acquisition.snapshot())
        assert seconds * 1000 == attempts[-1]['retry_delay_ms']
        return len(attempts) == 3

    def cache_video(*_args):
        switched.acquisition.mark('first_cached_video')
        return 'eof'

    with patch.object(platform, 'play_url', side_effect=[login_error, wrapped, (address, 10000, 0)]), \
            patch.object(switched, '_capture', side_effect=cache_video) as capture, \
            patch.object(switched, 'cancelled', SimpleNamespace(is_set=lambda: False, wait=wait_for_retry)), \
            patch.object(media.recording, 'ffmpeg_path', return_value='ffmpeg'):
        switched._run()
    capture.assert_called_once()
    assert len(issues) == 2 and all("需要有效登录" in detail and secret not in detail for detail in issues)
    for receipt in attempts[:2]:
        assert receipt['error_kind'] == 'LoginRequiredError' and receipt['error_phase'] == 'play_url'
        assert receipt['quality_switch']['result'] == 'retrying' and 'actual_quality' not in receipt
    assert [receipt['retry_delay_ms'] for receipt in attempts] == [500, 1000, 1500]
    assert len({receipt['quality_switch']['id'] for receipt in attempts}) == 1
    assert attempts[-1]['quality_switch']['result'] == 'video_cached'
    assert attempts[-1]['quality_switch']['actual_quality'] == 10000
    assert attempts[-1]['previous_attempt']['error_kind'] == 'LoginRequiredError'
    assert secret not in json.dumps(attempts) and address not in json.dumps(attempts)

    # Descriptor packets exercise the real capture routing without a media codec.
    decoder.seed = {}
    decoder.platform = None
    decoder.acquisition.begin(0)
    history = SimpleNamespace(lock=threading.RLock(), origin=None, append_packet=Mock(), append=Mock(),
                              audio=SimpleNamespace(append_at=Mock()), analysis_seconds=60)
    history.set_origin = lambda value: setattr(history, 'origin', value)
    decoder.history = history
    audio = SimpleNamespace(pts=0, time_base=1., planes=[b'\0' * 4], samples=1)
    frame = SimpleNamespace(pts=-.01, time_base=1., width=2560, height=1440)
    packets = [SimpleNamespace(size=1, stream=SimpleNamespace(type=kind), decode=lambda f=f: [f])
               for kind, f in (('audio', audio), ('video', frame))]
    context = SimpleNamespace(name='h264', extradata=b'')
    container = SimpleNamespace(streams=SimpleNamespace(video=[SimpleNamespace(codec_context=context,
        width=2560, height=1440, average_rate=60)]), demux=lambda: iter(packets))
    process = SimpleNamespace(pid=1, stdout=io.BytesIO(b'header'),
        stderr=io.BytesIO(('HTTP error 403 Forbidden ' + address).encode()),
        poll=lambda: 0, wait=Mock(return_value=0), returncode=0, terminate=Mock())
    def open_input(source, *_args, **_kwargs):
        assert source.read(1) == b'h'
        return nullcontext(container)
    decoder.preview_frames = SimpleNamespace(submit=Mock())
    with patch.object(media.subprocess, 'Popen', return_value=process) as launch, \
            patch.object(media.recording, '_adopt_process'), patch.object(process_control, '_kernel32', None), \
            patch.object(media, 'av', SimpleNamespace(open=open_input)), \
            patch.object(media, 'recording_template', return_value=nullcontext()):
        assert decoder._capture('ffmpeg', address, {'Cookie': secret}) == 'eof'
    assert decoder.events.playback_issue.emit.call_args_list[-2].args == ("",)
    assert "正在重连" in decoder.events.playback_issue.emit.call_args.args[0]
    decoder.preview_frames.submit.assert_called_once_with(decoder, history, frame, -.01)
    decoder.preview_frames = None
    assert launch.call_args.kwargs['stderr'] == subprocess.PIPE
    milestones = decoder.acquisition.snapshot()['milestones_ms']
    assert {'ffmpeg_started', 'first_byte', 'input_opened', 'first_packet', 'first_audio_frame',
            'clock_anchored', 'first_video_frame', 'first_cached_video', 'ffmpeg_exited'} <= milestones.keys()
    assert process.stdout.closed and process.stderr.closed
    assert decoder.process is None
    assert 'http_403' in decoder.acquisition.snapshot()['error_codes']
    assert secret not in json.dumps(decoder.acquisition.snapshot())
    capture_trace = decoder.acquisition
    decoder.acquisition = diagnostic.StreamAcquisition()
    failed_process = SimpleNamespace(**dict(vars(process), stdout=io.BytesIO(),
        stderr=io.BytesIO(b'Invalid data found when processing input'), returncode=1))
    with patch.object(decoder, '_resolve', return_value=(address, {})), \
            patch.object(decoder, 'cancelled', cancelled), \
            patch.object(media.recording, 'ffmpeg_path', return_value='ffmpeg'), \
            patch.object(media.subprocess, 'Popen', return_value=failed_process), \
            patch.object(media.recording, '_adopt_process'), patch.object(process_control, '_kernel32', None), \
            patch.object(media, 'av', SimpleNamespace(open=Mock(side_effect=RuntimeError('Invalid data found')))):
        decoder._run()
    failed = decoder.acquisition.snapshot()
    assert failed['outcome'] == 'error' and failed['error_phase'] == 'input_open'
    assert failed['ffmpeg_exit_code'] == 1 and 'invalid_data' in failed['error_codes']
    assert failed_process.stdout.closed and failed_process.stderr.closed

    # A CHZZK HLS playlist can label fragmented MP4 segments .m4v.
    playlist = 'https://cdn.invalid/live.M3U8?quality=high'
    headers = {'Referer': 'https://chzzk.naver.com/'}
    command = media.decode_command('ffmpeg', playlist, headers, 0, platform_kind='chzzk')
    before_input = command[:command.index('-i')]
    for option, value in (('-f', 'hls'), ('-extension_picky', '0'),
                          ('-protocol_whitelist', 'http,https,tcp,tls,crypto'),
                          ('-format_whitelist', 'hls,mov,mpegts')):
        assert option in before_input and before_input[before_input.index(option) + 1] == value, option
    assert command[command.index('-i') + 1] == playlist
    assert before_input[before_input.index('-headers') + 1] == 'Referer: https://chzzk.naver.com/\r\n'
    for kind, url in (('huya', playlist), ('chzzk', 'http://cdn.invalid/live.m3u8'),
                      ('chzzk', 'https://cdn.invalid/live.ts?name=fake.m3u8'),
                      ('chzzk', 'file:///sample.m3u8')):
        ordinary = media.decode_command('ffmpeg', url, headers, 0, platform_kind=kind)
        assert '-extension_picky' not in ordinary

    # Keep the provider-owned reader alive through
    # FFmpeg startup and release it even when creating the process fails.
    for platform_kind, is_retained in (('youtube', True), ('youtube', False), ('twitch', False),
                                       ('qie', True), ('qie', False)):
        decoder.platform = SimpleNamespace(kind=platform_kind)
        source = SimpleNamespace(url='http://127.0.0.1:12345/media/fixture', stop=Mock())
        relay = SimpleNamespace(url='http://127.0.0.1:12346/resource.m3u8', stop=Mock())
        startup_error = OSError('fixture FFmpeg launch failure')
        with patch.object(media_sources, 'take', return_value=source if is_retained else None) as take, \
                patch('ddm.global_danmaku.request_proxy', return_value=''), \
                patch('ddm.hls_proxy.HlsProxy', return_value=relay) as wrap, \
                patch.object(media.subprocess, 'Popen', side_effect=startup_error) as launch:
            try:
                decoder._capture('ffmpeg', address, {})
            except OSError as exc:
                assert exc is startup_error
            else:
                raise AssertionError('FFmpeg startup failures must reach the retry loop')
        take.assert_called_once_with(address)
        command = launch.call_args.args[0]
        timeout = command[command.index('-rw_timeout') + 1]
        if is_retained:
            wrap.assert_not_called()
            assert timeout == ('40000000' if platform_kind == 'qie' else '6000000')
            assert command[command.index('-i') + 1] == source.url
            assert not {'-http_persistent', '-http_multiple', '-seg_max_retry'}.intersection(command)
            source.stop.assert_called_once_with()
        elif platform_kind == 'qie':
            wrap.assert_not_called()
            assert timeout == '6000000'
            assert command[command.index('-i') + 1] == address
            assert '-seg_max_retry' not in command
        else:
            wrap.assert_called_once_with(address, {}, '')
            assert timeout == '30000000'
            assert command[command.index('-i') + 1] == relay.url and '-seg_max_retry' in command
            relay.stop.assert_called_once_with()
    # The same input wait must survive a 25-second Qie segment gap, then time out.
    decoder.platform = SimpleNamespace(kind='qie')
    for retained, expected_polls in ((True, 2), (False, 1)):
        terminated = threading.Event()
        idle_process = SimpleNamespace(pid=1, stdout=io.BytesIO(), stderr=io.BytesIO(), returncode=1,
            poll=lambda: 1 if terminated.is_set() else None, terminate=terminated.set, wait=Mock())
        clock = Mock(side_effect=[0., 25., 41.])

        def wait_for_watchdog(*_args, **_kwargs):
            assert terminated.wait(3), 'watchdog did not stop an expired input'
            raise OSError('fixture input closed')

        with patch.object(media, 'time', SimpleNamespace(monotonic=clock)), \
                patch.object(media_sources, 'take', return_value=source if retained else None), \
                patch.object(media.subprocess, 'Popen', return_value=idle_process), \
                patch.object(media.recording, '_adopt_process'), patch.object(process_control, '_kernel32', None), \
                patch.object(media, 'av', SimpleNamespace(open=wait_for_watchdog)):
            assert decoder._capture('ffmpeg', address, {}) == 'frame_timeout'
        assert clock.call_count == 1 + expected_polls
    decoder.platform = None

    # A real pipe must be drained beyond its capacity; never persist its raw text.
    pipe_trace = diagnostic.StreamAcquisition()
    pipe_trace.begin(0)
    python = Path(sys.executable)
    if python.name.lower() == 'pythonw.exe':
        python = python.with_name('python.exe')
    child = subprocess.Popen([str(python), '-c',
        "import sys; sys.stderr.write('DO_NOT_LOG_PRIVATE_VALUE' * 10000 + '\\nHTTP error 503\\n')"],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
    reader = threading.Thread(target=pipe_trace.read_stderr, args=(child.stderr,), daemon=True)
    reader.start()
    try:
        assert child.wait(timeout=5) == 0
        reader.join(2)
        assert not reader.is_alive() and child.stderr.closed
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=2)
    assert pipe_trace.snapshot()['error_codes'] == ['http_503']
    assert secret not in json.dumps(pipe_trace.snapshot())
    with patch.dict(os.environ, DDM_MATCH_DIAGNOSTICS='0'):
        disabled = diagnostic.StreamAcquisition()
        disabled.select_quality(2000004, 2000004, 10000)
        disabled.begin(0)
        disabled.quality(requested=250, actual=1004000)
        disabled.phase('receive')
        assert disabled.error(LoginRequiredError(secret)) == 'LoginRequiredError'
        disabled.mark('first_byte')
        disabled.exited(1)
        disabled.finish('error')
        assert disabled.snapshot() == {}
        decoder.acquisition = disabled
        quiet_process = SimpleNamespace(**dict(vars(process), stdout=io.BytesIO(b'header'), stderr=None))
        with patch.object(media.subprocess, 'Popen', return_value=quiet_process) as launch, \
                patch.object(media.recording, '_adopt_process'), patch.object(process_control, '_kernel32', None), \
                patch.object(media, 'av', SimpleNamespace(open=open_input)), \
                patch.object(media, 'recording_template', return_value=nullcontext()):
            assert decoder._capture('ffmpeg', address, {}) == 'eof'
        assert launch.call_args.kwargs['stderr'] == subprocess.DEVNULL
        assert quiet_process.stdout.closed and disabled.snapshot() == {}
    decoder.acquisition = capture_trace

    probe = diagnostic.PlaybackProbe(host, Path('unused-stream-diagnostics.jsonl'))
    probe.pipeline_sources = ((0, decoder),)
    try:
        state = probe.snapshot()
        assert state['source_pipelines'][0]['acquisition']['milestones_ms']['first_video_frame'] >= 0
        assert secret not in json.dumps(state) and 'private.invalid' not in json.dumps(state)
    finally:
        probe.pipeline_sources = ()
        probe.deleteLater()
        app.processEvents()
    return dict(passed=True, startup_milestones=True, resolve_phase=True, retry_failure=True, quality_switch=True,
                bounded_errors=True, no_raw_secrets=True, pipe_drained=True, disabled=True, media_generated=False,
                tencent_ad_wait=True, main_source_switch=True, terminal_live_end=True, public_retry_reason=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', type=Path, required=True)
    args = parser.parse_args()
    sys.path[:0] = [str(args.host.resolve()), str(Path(__file__).resolve().parents[1])]
    os.environ['DDM_NO_SAVE'] = '1'
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtWidgets import QApplication, QWidget
    app = QApplication([])
    host = QWidget()
    try:
        package = 'plugins.match_sync.'
        print(check(app, host, import_module(package + 'diagnostics'),
                    import_module(package + 'media'), import_module(package + 'video')))
    finally:
        host.close()
        app.processEvents()
        app.shutdown()


if __name__ == '__main__':
    main()
