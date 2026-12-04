"""Exercise the stock 2.1 replay slider and live button with a deterministic IPTV cache."""
from importlib import import_module
from collections import deque
from concurrent.futures import Future
from math import isclose
from time import monotonic
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtGui import QColor


def check_available(replay, package):
    stock = import_module(package + '.replay')
    video = import_module(package + '.video')
    origin = 1000.
    now = origin + 300.
    peer = video.VideoHistory(disk_cache=True)
    peer.origin = origin
    peer.audio.end = peer.audio.capacity = 301 * stock.RATE
    peer.frames.extend(((origin, b''), (now, b'')))
    peer.intervals.append((origin, now))
    states = [(origin + tick / 4, {'main': 0., 'peer': 0.}) for tick in range(1201)]
    history = stock.ReplayTimeline(300)
    history.states = deque(states)
    cache = [(0., 300.)]

    def equal():
        ranges = replay.ranges(now)
        expected = (ranges[-1][0], ranges[0][1]) if ranges else None
        assert replay.available(now, {}) == expected, (ranges, replay.available(now, {}))
        return expected

    with (patch.object(replay, 'timeline', history), patch.object(replay, 'key', 'main', create=True),
          patch.object(replay.native, 'origin', origin), patch.object(replay.native, 'delay', 0.),
          patch.object(replay, 'read_cache', return_value=cache), patch.object(replay, 'peer_histories', return_value={'peer': peer})):
        with patch.object(replay, 'segment', wraps=replay.segment) as segment:
            assert replay.available(now, {}) == (origin, now) and segment.call_count == 2
        cache[:] = []
        assert equal() is None
        cache[:] = [(20., 80.), (180., 200.), (250., 300.)]
        # Video gaps, inclusive mpv endpoints and an exclusive audio end.
        peer.intervals = deque([(origin, origin+50.), (origin+100., origin+205.), (origin+225., now)])
        peer.audio.end, peer.audio.capacity = 260 * stock.RATE, 102 * stock.RATE
        assert equal() == (origin + 180., origin + 259.75)
        peer.audio.end = 280 * stock.RATE  # eviction between two bar refreshes
        peer.audio.capacity = 50 * stock.RATE
        assert equal() == (origin + 250., origin + 279.75)
        peer.audio.end = 400 * stock.RATE
        assert equal() is None
        peer.audio.capacity = 301 * stock.RATE
        peer.audio.end = 301 * stock.RATE
        # A later state can move below the native cache floor despite older
        # playable values. Keep the same reverse cutoff as the slider's seek.
        history.states[1000] = (origin + 250., {'main': -240., 'peer': 0.})
        assert equal() == (origin + 250.25, now)
        replay.native.delay = 2.
        history.states[-1] = (now, {'main': 0.})  # missing secondary history
        history.states[-2] = (now-.25, {'main': 0., 'peer': 20.})  # peer after latest frame
        history.states[-3] = (now-.5, {'main': 0., 'peer': -200.})  # manual offset inside a gap
        assert equal() == (origin + 252., now-.75)
        history.seconds = 1.
        assert equal() == (now-1., now-.75)
        history.seconds = .76
        assert equal() == (now-.75, now-.75)
        # An overlapping older connection may cover video but different PCM.
        # The stock reverse traversal resolves this ambiguous PTS.
        peer.retained = (video.VideoHistory(disk_cache=True),)
        peer.retained[0].frames.extend(((origin, b''), (now+1., b'')))
        peer.retained[0].origin = origin
        peer.retained[0].audio.end = 42 * stock.RATE
        assert equal() == (now-.75, now-.75)


def exercise(plugin):
    match = plugin.workspace
    assert match.add_room('101') and match.add_room('102')
    main, peer = match.rows.values()
    replay, native = plugin.tools.native_replay, match.native_picture
    stock = match.replay
    package = type(match).__module__.rsplit('.', 1)[0]
    check_available(replay, package)
    replay_module = import_module(type(replay).__module__)
    preview_module = import_module(type(replay.preview).__module__)
    crops = plugin.tools.native_crops
    crop_module = import_module(type(crops).__module__)
    native_module = import_module(type(native).__module__)
    controls = import_module(package + '.replay_control')
    chat = import_module(package + '.chat_control')
    bar_module = import_module(package + '.replay')
    rate = bar_module.RATE
    start = monotonic()
    now = start
    timer = SimpleNamespace(monotonic=lambda: now)
    player = Mock(state='playing', paused=False)
    spans = [(20., 26.), (28., 45.)]
    player.cached_seek_ranges.side_effect = lambda: tuple(spans)
    player.seek_cached.side_effect = lambda requested: any(a <= requested <= b for a, b in spans)
    player.set_paused.side_effect = lambda paused: setattr(player, 'paused', paused)
    history = SimpleNamespace(origin=start - 15, audio=SimpleNamespace(capacity=55*rate, end=55*rate))
    history.bounds_at = lambda _target: (start - 3, start + 30)
    decoder = SimpleNamespace(history=history)

    def sample(seconds, media):
        nonlocal now
        now = start + seconds
        player.playback_timing.return_value = media, None
        native.observe()
        scene = native.scene_time(now)
        shifts = {main.room_id: scene - now, peer.room_id: scene + native.delay - 6 - now}
        match.rendered_shifts = shifts
        # Stock health may isolate audio while the linked picture has a frame.
        replay.observe(now, now, {main.room_id: shifts[main.room_id]})
        return replay.presentation(now, shifts, now)

    with (patch.object(main, 'platform', SimpleNamespace(kind='m3u')),
          patch.object(match, 'running', True), patch.object(match, 'split_presentation', False),
          patch.object(native, 'row', main), patch.object(native, 'player', player),
          patch.object(native, 'delay', 1.5), patch.object(peer, 'decoder', decoder),
          patch.object(peer, 'actual_position', start), patch.object(peer, 'sync_state', '暂时隔离'),
          patch.object(match.audio, 'clock', side_effect=lambda: now),
          patch.object(native_module, 'monotonic', timer.monotonic),
          patch.object(replay_module, 'monotonic', timer.monotonic),
          patch.object(preview_module, 'monotonic', timer.monotonic),
          patch.object(crop_module, 'monotonic', timer.monotonic),
          patch.object(controls, 'time', timer), patch.object(bar_module, 'time', timer),
          patch.object(replay, 'stock_rebuild_chat', wraps=replay.stock_rebuild_chat) as rebuild,
          patch.object(match.panel, 'add_events', wraps=match.panel.add_events) as batches,
          patch.object(match, '_reload_picture') as reload_picture):
        for tick in range(49):
            sample(tick / 4, 20. + tick / 4)
            # Use the normal screenshot owner. Give distinct captured frames
            # to the actual slider so a current-image substitution is visible.
            future = Future()
            pixel = b'\x00\x00\xff\x00' if tick <= 24 else b'\xff\x00\x00\x00'
            future.set_result(dict(format='bgr0', w=8, h=8, stride=32, data=pixel * 64))
            player.request_video_frame.return_value = future
            crops.render()
            crops.render()
        state = replay.state()
        assert state['available'] and len(state['ranges']) == 2, state
        assert 10 <= state['preview']['count'] <= 13 and state['preview']['bytes'] <= state['preview']['byte_limit']
        assert player.request_video_frame.call_count == state['preview']['count']
        assert state['ranges'][-1][0] >= start + 3, state
        bar = match.replay_bar
        bar.refresh(force=True)
        assert bar.slider.isEnabled() and not bar.back.isEnabled()
        for seconds, label in ((4.5, 'before'), (5.02, 'on-first-frame'), (5.2, 'next-frame'), (8., 'after-gap')):
            replay.record_message(start + seconds, dict(text=label, uname='回看测试', source_room=peer.room_id))
        # Use the real Qt drag/release signals in the store bar.
        target = start + 5
        bar.slider.setSliderDown(True)
        bar.slider.dragging = True
        requests = player.request_video_frame.call_count
        for elapsed, color in ((5., 'red'), (8., 'blue')):
            value = round((start + elapsed - bar.window_start) * 1000)
            bar.slider.sliderMoved.emit(value)
            preview = replay.state()['preview']
            assert preview['visible'] and abs(preview['displayed_media'] - (20 + elapsed)) <= .65, preview
            assert replay.preview.overlay.image.pixelColor(0, 0) == QColor(color)
        bar.slider.sliderMoved.emit(round((start + 7. - bar.window_start) * 1000))
        assert not replay.state()['preview']['visible']  # real mpv cache gap
        assert player.request_video_frame.call_count == requests and not player.seek_cached.called
        bar.slider.dragging = False
        bar.slider.setValue(round((target - bar.window_start) * 1000))
        bar.slider.setSliderDown(False)
        assert replay.active and replay.state()['seek_pending'] and bar.back.isEnabled()
        assert isclose(player.seek_cached.call_args.args[0], 25., abs_tol=.02)
        assert rebuild.call_count == 0
        held, offsets = sample(12.12, 32.12)  # previous PTS arrives after accepted seek
        assert replay.state()['seek_pending']
        assert not list(chat.replay_chat_events(match, held, offsets)) and rebuild.call_count == 0
        assert isclose(held + offsets[peer.room_id], start + 12. - 6., abs_tol=.03)
        shown, offsets = sample(12.24, 25.04)
        assert not replay.state()['seek_pending']
        assert isclose(shown + offsets[peer.room_id], start + 5.04 - 6, abs_tol=.03)
        assert rebuild.call_count == 1 and isclose(rebuild.call_args.args[0], shown)
        events = batches.call_args.args[0]
        assert events[0]['_replay_divider'] and [event['text'] for event in events[1:]] == ['before', 'on-first-frame']
        assert not list(chat.replay_chat_events(match, shown, offsets))
        shown, offsets = sample(12.45, 25.25)
        assert [event['text'] for event in chat.replay_chat_events(match, shown, offsets)] == ['next-frame']
        assert not list(chat.replay_chat_events(match, shown, offsets)) and rebuild.call_count == 1
        match._native_controls(main)
        assert replay.active and player.seek_cached.call_count == 1
        # An uncached middle interval snaps forward to the next common range.
        assert replay.seek_target(start + 7., now, {}) == start + 8.
        assert replay.advance_gap(start + 7., now, {}) is not None
        assert isclose(player.seek_cached.call_args.args[0], 28., abs_tol=.02)
        assert rebuild.call_count == 1
        sample(12.65, 28.)
        assert rebuild.call_count == 2 and batches.call_args.args[0][-1]['text'] == 'after-gap'
        before = replay.state()['cursor']
        match._pause_picture()
        assert main.paused and player.paused
        sample(14.5, 28.)
        assert replay.state()['cursor'] == before and replay.state()['paused']
        match.audio.update_snapshot()
        assert match.audio.snapshot == (1., ())
        independent = (start + 12., start + 9.)
        with (patch.dict(match.independent_playback, {peer.room_id: independent}),
              patch.object(peer, 'audio_controls', (True, 'stereo', 1.))):
            # All three visual consumers receive clock + this shift. An
            # independent source continues live across a paused group seek.
            shown, offsets = replay.presentation(now, {peer.room_id: -3.})
            assert isclose(shown + offsets[peer.room_id], now - 3.)
            match.seek_replay(start + 3.5)
            shown, offsets = replay.presentation(now, {peer.room_id: -3.})
            assert isclose(shown + offsets[peer.room_id], now - 3.)
            match.audio.update_snapshot()
            assert match.audio.snapshot[1] == ((history, independent, 1., 'stereo', 1.),)
            match.seek_replay(start + 8.)
            sample(14.65, 28.)
            assert rebuild.call_count == 2  # the superseded seek was never shown
        match._pause_picture()
        sample(14.75, 28.25)
        assert replay.state()['cursor'] > before
        with patch.object(player, 'seek_cached', return_value=False):
            match.seek_replay(start + 4)
            assert replay.active and not replay.state()['seek_pending']
        # Returning uses the original live trajectory, with the main trim still
        # in place, even though the cached video now displays an older frame.
        bar.back.click()
        assert not replay.active and replay.state()['seek_pending']
        target = player.seek_cached.call_args.args[0]
        assert isclose(target, 34.75, abs_tol=.02), target
        sample(15., 28.5)
        assert replay.state()['seek_pending']
        sample(15.25, target + .25)
        assert not replay.state()['seek_pending'] and not replay.following_player
        assert native.delay == 1.5
        reload_picture.assert_not_called()
        match.seek_replay(start + 4)
        assert replay.active
        sample(15.5, 24.)
        # The live target can have been evicted or never buffered. Reopen
        # exactly once and reapply the main trim once the new cache has it.
        def reload_session():
            native.release()
            native.player, native.row = player, main
            native.epoch += 1
            native._set_delay(0.)

        reload_picture.side_effect = reload_session
        spans[:] = [(21., 26.)]
        bar.back.click()
        reload_picture.assert_called_once()
        assert replay.state()['restoring_delay'] == 1.5 and native.delay == 0.
        spans[:] = [(35., 55.)]
        sample(16., 40.)
        sample(16.25, 40.25)
        sample(16.5, 40.5)
        assert native.delay == main.delay.value() == 1.5
        assert replay.state()['restoring_delay'] is None
        for tick in range(1, 12):
            sample(16.5 + tick/4, 39. + tick/4)
        match.seek_replay(start + 18.)
        assert replay.active
        native.epoch += 1
        assert not replay.active and not replay.following_player
        sample(20., 42.)
        assert not replay.state()['active'] and not replay.state()['available']
        replay.detach()
        assert match.replay is stock and not stock.active


if __name__ == '__main__':
    import check_f1_monitor
    with patch.object(check_f1_monitor, 'exercise', exercise):
        check_f1_monitor.main()
    print('PASS: stock replay controls, native cache gaps, peer time, pause, live return and reconnect')
