"""Verify common buffered time selection, freshness and one-time F1 admission."""
import argparse
from pathlib import Path
import sys
from threading import RLock
from time import monotonic
from types import SimpleNamespace
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from plugins.match_sync.alignment_playhead import common_start, prepare_long_alignment


def history(intervals, gap=0.):
    return SimpleNamespace(lock=RLock(), intervals=intervals, arrival_gap=gap,
                           bounds_at=lambda t:next((bounds for bounds in intervals if bounds[0] <= t <= bounds[1]), None),
                           bounds=lambda: (intervals[0][0], intervals[-1][1]))


def check():
    main = history([(100., 135.), (160., 250.)])
    peer = history([(170., 195.), (260., 290.)], gap=14.)
    # Shift the peer's windows by -60 seconds. The valid joint windows are
    # [110,116] and [200,211], after accounting for a 5+14 second reserve.
    assert common_start([(main, 0), (peer, 60)], 241., 5.) == 211.
    assert common_start([(main, 0), (peer, 60)], 115., 5.) == 115.
    assert common_start([(main, 0), (peer, 60)], 141., 5.) == 116.
    assert common_start([(main, 0), (peer, 250)], 200., 5.) is None
    assert common_start([(peer, 0), (main, -60)], 241., 5.) == 260.
    rows = {k: SimpleNamespace(decoder=SimpleNamespace(history=h, last_frame_received=monotonic()),
                               user_confirmed=False, match_confirmed=False, needs_epoch_samples=False, paused=False)
            for k, h in [('main', main), ('peer', peer)]}
    viewer = SimpleNamespace(alignment_search_seconds=300, replay=SimpleNamespace(active=False),
                             alignment=SimpleNamespace(reference='main', lags={'main':0, 'peer':60}),
                             rows=rows, live_clock=lambda:250., shifts=lambda:{'main':viewer.stable_reference_shift},
                             rematch_rooms=set(), rematch_admit={'peer'}, admitted_rooms={'main'}, independent_shifts={},
                             safety_buffer=SimpleNamespace(target=4.), reserve_seconds=5.,
                             audio=Mock(), rendered_shifts={}, stable_reference_shift=-9.)
    # A previously confirmed peer still waiting at the join gate may be seated.
    rows['peer'].match_confirmed=True
    assert prepare_long_alignment(viewer, 'peer', 60.)
    assert viewer.stable_reference_shift == -39.
    viewer.audio.flush.assert_called_once()
    viewer.rematch_admit.clear()
    assert prepare_long_alignment(viewer, 'peer', 60.)
    viewer.audio.flush.assert_called_once()
    viewer.rematch_admit.add('peer')
    rows['peer'].decoder.last_frame_received -= 60.
    assert not prepare_long_alignment(viewer, 'peer', 60.)
    viewer.audio.flush.assert_called_once()
    viewer.alignment_search_seconds=None
    assert prepare_long_alignment(viewer, 'peer', 60.)
    viewer.audio.flush.assert_called_once()
    print('PASS signed common playback, discontinuities, burst reserve, stale source, admission retry and no repeat seek')


def check_fp2_tracking():
    from plugins.match_sync import alignment_control
    from plugins.match_sync.engine import Alignment, Match

    # Actual FP2 samples at 21:03:06-10, just before the erroneous rewind.
    position = 350302.23524999997
    before = 54.620583333366085
    latest = 54.820583333377726
    assert latest - before > .2
    source_histories = [history([(349986.15524999995,350367.39524999994)]),
                        history([(349884.4558333333,350377.61583333334)], gap=20.)]
    rows = {key:SimpleNamespace(room_id=key, decoder=SimpleNamespace(history=h, last_frame_received=monotonic()),
                                user_confirmed=False, match_confirmed=(key=='peer'), paused=False,
                                refresh_status=lambda:None, mismatch_streak=None, needs_epoch_samples=False)
            for key,h in zip(('main','peer'), source_histories)}
    alignment=Alignment()
    alignment.select_reference('main')
    alignment.lags['peer']=before
    row=rows['peer']
    row.large_candidate=(before,4,monotonic(),1.)
    viewer=SimpleNamespace(running=True, generation=3, alignment_search_seconds=300, rows=rows,
                           alignment=alignment, automatic=Mock(), replay=SimpleNamespace(active=False),
                           live_clock=lambda:position, stable_reference_shift=0.,
                           shifts=lambda:{'main':viewer.stable_reference_shift,'peer':alignment.lags['peer']},
                           safety_buffer=SimpleNamespace(target=6.), reserve_seconds=5., audio=Mock(),
                           independent_shifts={}, admitted_rooms={'main'}, rendered_shifts={},
                           rematch_admit=set(), rematch_rooms=set(), compare=Mock(isChecked=lambda:False))

    def apply(lag, error):
        alignment_control._matched(viewer, 3, {'peer':Match(lag, .97, '已精校正共同比赛画面',
                                                           refined=True, playback_error=error)})

    for lag,error in ((54.68058333336376,.03999999997904524),(latest,.14999999999417923),
                      (latest,.20000000001164153),(latest,.20000000001164153)):
        apply(lag,error)
        assert row.match_confirmed and viewer.stable_reference_shift == 0.
        viewer.audio.flush.assert_not_called()
    assert before < alignment.lags['peer'] < latest
    # A genuinely wrong displayed frame can still lose confirmation. Its
    # tracker subsequently recovering inside the same buffered interval must
    # not rewind both feeds to restore initial HLS headroom.
    apply(latest,-3.0600000000558794)
    assert not row.match_confirmed
    apply(latest,0.)
    assert row.match_confirmed and viewer.stable_reference_shift == 0.
    viewer.audio.flush.assert_not_called()
    assert prepare_long_alignment(viewer,'peer',latest+.35)
    viewer.audio.flush.assert_not_called()
    # A delivery tail remains pending. A later segment in this same epoch
    # proves a real internal hole and allows a new common position.
    viewer.live_clock=lambda:position+32.
    assert prepare_long_alignment(viewer,'peer',latest)
    assert viewer.stable_reference_shift == 0.
    viewer.audio.flush.assert_not_called()
    source_histories[1].intervals.append((350470.,350540.))
    assert prepare_long_alignment(viewer,'peer',latest)
    assert viewer.stable_reference_shift < -15.
    viewer.audio.flush.assert_called_once()
    viewer.audio.flush.reset_mock()
    viewer.live_clock=lambda:position
    viewer.stable_reference_shift=0.
    # Reconnect replaces the peer's media epoch. Its new lag and cache
    # boundaries must go through admission again.
    row.needs_epoch_samples=True
    viewer.rematch_admit.add('peer')
    assert prepare_long_alignment(viewer,'peer',68.22)
    assert viewer.stable_reference_shift < -10
    viewer.audio.flush.assert_called_once()
    print('PASS FP2 small tracking correction, real discrepancy and epoch replacement')
    check_fp2_hls_tail(viewer)


def check_fp2_hls_tail(viewer):
    # Recorded FP2 at 489.5 s: PTS targets were 0.113 s from the peer tail
    # and 57 s from the main tail. The next tick still had the same HLS epoch.
    clock=351762.4690851903
    lag=59.48437166340804
    original_tail=351822.1135
    peer=viewer.rows['peer']
    main_history=history([(351626.5224791666,351819.84247916663)],5.157)
    peer_history=history([(351694.03349999996,original_tail)],16.688)
    viewer.rows['main'].decoder.history=main_history
    peer.decoder.history=peer_history
    viewer.alignment.lags['peer']=lag
    viewer.rematch_admit.clear()
    peer.needs_epoch_samples=False
    peer.match_confirmed=True
    viewer.stable_reference_shift=0.
    viewer.audio.flush.reset_mock()
    for mixed in (False,True):
        peer.user_confirmed=mixed
        if mixed:
            viewer.admitted_rooms.add('peer')
        peer_history.intervals[0]=(351694.03349999996,original_tail)
        for elapsed in (0.,.516,6.5):
            viewer.live_clock=lambda:clock+elapsed
            assert prepare_long_alignment(viewer,'peer',59.48269624837228)
            assert viewer.stable_reference_shift==0.
            viewer.audio.flush.assert_not_called()
        # A continuous delivery resumes at the existing target without seeking.
        peer_history.intervals[0]=(351694.03349999996,original_tail+20.)
        assert prepare_long_alignment(viewer,'peer',lag)
        assert viewer.stable_reference_shift==0.
        viewer.audio.flush.assert_not_called()
    print('PASS FP2 same-epoch HLS tail, comparison and mixed audio, pending and resumed')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host',type=Path,default=Path.cwd())
    sys.path.insert(0,str(parser.parse_args().host.resolve()))
    check()
    check_fp2_tracking()
