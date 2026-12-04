"""Exercise live alignment and mix admission using deterministic scene descriptors."""
import argparse
import os
from pathlib import Path
import random
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch


class SourceHistory:
    def __init__(self):
        self.lock = threading.Lock()
        self.analysis_seconds = 60
        self.origin = 0.
        self.details = []

    def snapshots(self):
        return self.details[::4]

    def bounds(self):
        return (0., self.details[-1].time + 10.)

    def bounds_at(self, stamp):
        return self.bounds()


def check(viewer, sample_type, app):
    from PySide6.QtGui import QImage
    from plugins.match_sync import alignment_control
    from plugins.match_sync.media import Decoder

    viewer.match_settings_button.click()
    toggle = viewer.match_settings.decorated_alignment
    assert not toggle.isChecked() and viewer.alignment.automatic
    viewer.match_settings.hide()
    histories = [SourceHistory(), SourceHistory()]
    for key, history in zip(('1', '2'), histories):
        viewer.add_room(key)
        decoder = SimpleNamespace(history=history, region_frames=None, lock=history.lock)
        decoder.set_decorated_alignment = lambda enabled, d=decoder: Decoder.set_decorated_alignment(d, enabled)
        viewer.rows[key].decoder = decoder
    main, secondary = viewer.rows.values()
    verified_offsets = []
    viewer.allow_verified_offset = lambda row, value: verified_offsets.append((row.room_id, value))
    assert 'verified_delay_bound' not in secondary.preferences()
    viewer.running = True
    now = end = 100.
    seen = []
    viewer.results.matched.connect(lambda epoch, results: seen.append(results['2']))

    def scan(mode='common', count=101, *, repeat=False, region=None, buffered_ahead=.1):
        nonlocal now, end
        now += 10.
        if not repeat:
            end += 10.
            for index, history in enumerate(histories):
                rng = random.Random(int(end) + (index if mode in ('different', 'returning') else 0))
                pixels = random.Random(int(end) + (index if region in ('different', 'returning') else 0))
                samples = []
                frames = []
                for i in range(count):
                    if mode == 'returning' and i == 101:
                        rng.seed(int(end) + 7)
                    if region == 'returning' and i == 101:
                        pixels.seed(int(end) + 7)
                    if mode == 'periodic' and i % 10 == 0:
                        rng.seed(int(end))
                    elif mode == 'cut' and index and i == 70:
                        rng.seed(int(end) + 1)
                    if not i or not index or mode != 'frozen':
                        signature, feature = rng.getrandbits(512), rng.randbytes(256)
                    stamp = end - (count - 1 - i) * .05
                    samples.append(sample_type(stamp, signature, 20., feature))
                    if region:
                        image = QImage(pixels.randbytes(512), 32, 16, 32, QImage.Format_Grayscale8)
                        frames.append((stamp, image.copy(), None))
                history.details = samples
                (main, secondary)[index].decoder.region_frames = frames
        viewer.canvas.frame_key = end - buffered_ahead
        calls = len(seen)
        viewer.analyse()
        deadline = time.perf_counter() + 5.
        while viewer.matching and time.perf_counter() < deadline:
            app.processEvents()
            time.sleep(.001)
        if viewer.alignment.automatic and '2' not in viewer.independent_playback:
            assert len(seen) == calls + 1, 'The matching worker did not return a result'
            assert not seen[-1].reason.startswith('匹配异常'), seen[-1]
        else:
            assert len(seen) == calls, 'Manual or independent playback started an automatic comparison'
        viewer._update_sync_health(end, viewer.shifts())
        viewer.audio.update_snapshot()
        tracks = {item[0] for item in viewer.audio.snapshot[1] if item[4] > 0}
        assert histories[0] in tracks and main.sync_state == '已同步' and not viewer.sync_waiting
        return histories[1] in tracks

    with patch.object(time, 'monotonic', side_effect=lambda: now), \
            patch.object(viewer, 'live_clock', side_effect=lambda: end), patch.object(viewer, 'render'):
        viewer.stable_reference_shift = -.1
        viewer.last_health_update = now - 1
        scan()
        scan()
        assert seen[-1].refined and secondary.awaiting_confirmation
        assert verified_offsets and verified_offsets[-1] == ('2', -viewer.alignment.lags['2'])
        viewer.confirm_alignment('2')
        assert scan() and secondary.match_confirmed and secondary.user_confirmed
        crops = ((0., 0., .5, 1.),) * 2
        secondary.auto_regions = ('1', crops)
        with patch.object(alignment_control, 'match_regions', side_effect=AssertionError('Disabled regional search')):
            assert scan('different', region='common') and seen[-1].mismatch_end is not None
        for _ in range(5):
            assert scan(repeat=True), 'A repeated window is not new evidence'
        for mode, count in (('frozen', 101), ('different', 8), ('periodic', 101), ('cut', 101)):
            for _ in range(5):
                assert scan(mode, count), 'Inconclusive pictures must preserve the confirmed track'
                assert not seen[-1].refined, (mode, seen[-1])
        assert scan() and seen[-1].refined
        for _ in range(8):
            admitted = scan('different')
        assert not admitted and not secondary.match_confirmed and secondary.mix_gain == 0, (
            'Persistent fresh dynamic mismatch still mixes the secondary', secondary.match_text,
            secondary.sync_state, secondary.match_confirmed, secondary.mix_gain)
        # The last ten seconds have matching pictures. The audience is
        # watching the earlier, different pictures at the playback position.
        for _ in range(3):
            assert not scan('returning', 301, buffered_ahead=10.1), 'Future pictures readmitted a mismatched track'
        for _ in range(5):
            admitted = scan()
        assert seen[-1].refined and secondary.match_confirmed and admitted
        # A cached shared game area takes precedence over unrelated full-frame overlays.
        old_serial, old_epoch = viewer.analysis_serial, viewer.generation
        applied = viewer.alignment.lags.copy()
        admitted_before = viewer.admitted_rooms.copy()
        viewer.alignment.candidates['2'] = (4., 1)
        secondary.mismatch_streak = (old_epoch, end, 2)
        secondary.large_candidate = (20., 2, now, end)
        toggle.click()
        assert viewer.context.setting('decorated_alignment') is True and viewer.alignment.automatic
        assert viewer.alignment.lags == applied and viewer.admitted_rooms == admitted_before
        assert secondary.match_confirmed and not viewer.alignment.candidates and not secondary.auto_regions[1]
        assert secondary.mismatch_streak is None and secondary.large_candidate is None
        calls = len(seen)
        viewer._analysis_finished(old_serial, old_epoch, {'2': seen[-1]})
        assert len(seen) == calls, 'A worker started before the toggle applied its result'
        secondary.auto_regions = ('1', crops)
        for _ in range(3):
            assert scan('different', region='common') and seen[-1].refined and seen[-1].regions == crops
        for _ in range(4):
            assert scan('different'), 'Missing region frames must not count as a failed region check'
        for _ in range(3):
            admitted = scan('different', region='different')
        assert not admitted and not secondary.match_confirmed
        for _ in range(3):
            assert not scan('different', 301, region='returning', buffered_ahead=10.1), 'Future region readmitted audio'
        viewer.toggle_independent('2')
        independent = viewer.independent_shifts.copy()
        toggle.click()
        assert not viewer.decorated_alignment and viewer.context.setting('decorated_alignment') is False
        assert secondary.decoder.region_frames is None and not secondary.auto_regions[1]
        assert '2' in viewer.independent_playback and viewer.independent_shifts == independent
        for _ in range(4):
            assert scan('different') and '2' in viewer.independent_playback
        viewer.toggle_independent('2')
        viewer.automatic.setChecked(False)
        for _ in range(4):
            assert scan('different') and not viewer.alignment.automatic


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--host', type=Path, required=True)
    args = parser.parse_args()
    sys.path[:0] = [str(args.host.resolve()), str(Path(__file__).resolve().parents[1])]
    os.environ.update(DDM_NO_SAVE='1', DDM_MATCH_DIAGNOSTICS='0', QT_QPA_PLATFORM='offscreen')
    from PySide6.QtWidgets import QApplication, QWidget
    from ddm import plugins
    from plugins.match_sync.engine import Sample
    from plugins.match_sync.viewer import Viewer

    app, host = QApplication([]), QWidget()
    host.settings, host.rooms = {}, []
    with tempfile.TemporaryDirectory() as directory:
        manager = plugins.PluginManager(window=host, plugins_dir=directory)
        viewer = Viewer(plugins.PluginContext(manager, 'alignment_loss_check'), {})
        try:
            check(viewer, Sample, app)
        finally:
            viewer.running = False
            for row in viewer.rows.values():
                row.decoder = None
            viewer.close()
    print('PASS: confirmed audio tracks follow fresh scene evidence and explicit playback modes')


if __name__ == '__main__':
    main()
