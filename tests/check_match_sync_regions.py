"""Common content can move/scale inside independent overlays; never infer time from stills."""
import argparse
import gc
from importlib import import_module
import os
from pathlib import Path
import sys
import time
import tempfile
import threading
import subprocess
import weakref
from types import SimpleNamespace
from unittest.mock import patch


def check_region_descriptor_cache(regions, media, image):
    from PySide6.QtGui import QImage

    crop = (.1, .1, .7, .6)
    frame = [(1., image, None)]
    expected = media.scene_feature(image, crop, (64, 24))
    assert regions.region_samples(frame, crop)[0].feature == expected
    equivalent = tuple(value + 1e-8 for value in crop)
    with patch.object(regions, 'scene_gray', side_effect=AssertionError('Pixel-equivalent crop recomputed')):
        sample, = regions.region_samples([(2., image, None)], equivalent)
        assert sample.time == 2. and sample.feature == expected

    shifted = (crop[0] + 1 / image.width(), *crop[1:])
    samples = regions.region_samples(frame, shifted)
    assert samples[0].feature == media.scene_feature(image, shifted, (64, 24)) != expected
    other = QImage(image)
    assert other.cacheKey() == image.cacheKey()
    with patch.object(regions, 'scene_gray', wraps=regions.scene_gray) as extract:
        assert regions.region_samples([(1., other, None)], shifted) == samples
        assert extract.call_count == 1, 'A different frame must start with its own slot'
        other.fill(100)
        changed, = regions.region_samples([(1., other, None)], shifted)
        assert extract.call_count == 2 and changed.feature == media.scene_feature(other, shifted, (64, 24))
    ref = weakref.ref(other)
    del extract, other
    gc.collect()
    assert ref() is None, 'Discarded frames must also release their descriptor slots'


def check_region_motion(regions, rng):
    import numpy as np
    from PySide6.QtGui import QImage

    cv2 = regions.cv2
    crops = ((0, 0, 1, 1), (0, 0, 1, 1))
    # Known geometry isolates the timing verifier from feature detection.
    signals = rng.integers(40, 210, (240, 8, 16), dtype=np.uint8)
    def pair(mode):
        lanes = [[], []]
        for i in range(240):
            common = cv2.resize(signals[i % 30 if mode == 'periodic' else i], (160, 90),
                                interpolation=cv2.INTER_NEAREST)
            for lane, frames in enumerate(lanes):
                pixels = common.copy()
                if mode == 'badge':
                    pixels[:] = 90
                    pixels[32:58, 55:105] = common[32:58, 55:105]
                elif mode == 'cut':
                    pixels[:] = 110 if i < 180 else 35 + lane * 80
                    if i == 180:
                        pixels[:] = common
                else:
                    pixels[60:, 102:] = 50 + lane * 100
                q = QImage(pixels.data, 160, 90, pixels.strides[0], QImage.Format_Grayscale8).copy()
                frames.append((100 + i / 10 + 1.4 * lane, q, None))
        return regions.match_region_motion(*lanes, crops, cv2)

    assert abs(pair('game').lag - 1.4) < .05
    assert pair('badge') is None, 'An animated badge spanning the centre cannot verify separate regions'
    assert pair('cut') is None, 'One simultaneous transition cannot confirm unrelated pictures'
    assert pair('periodic') is None, 'Comparable offsets in repeating gameplay must stay ambiguous'


def check(module):
    import cv2
    import numpy as np
    from PySide6.QtGui import QImage
    regions = import_module(module.__package__ + '.regions')
    rng = np.random.default_rng(14)
    check_region_motion(regions, np.random.default_rng(8))
    background = rng.integers(35, 200, (180, 320), dtype=np.uint8)
    background = cv2.GaussianBlur(background, (3, 3), 0)
    for _ in range(80):
        x, y = rng.integers((0, 0), (300, 160))
        cv2.rectangle(background, (int(x), int(y)), (int(x + 15), int(y + 12)), int(rng.choice((10, 240))), 2)
    def frame(t, wrapped=False, unrelated=False):
        image = background.copy()
        for index in range(14):
            phase = t * (1 + index * .11) + index + (13 if unrelated else 0)
            x = round(160 + 130 * np.sin(phase * .7))
            y = round(90 + 65 * np.cos(phase * .9))
            cv2.circle(image, (x, y), 8 + index % 4, 0 if index % 2 else 255, -1)
        if wrapped:
            canvas = np.full((180, 320), 210, np.uint8)
            canvas[16:160, 8:264] = cv2.resize(image, (256, 144))
            cv2.rectangle(canvas, (273, 10), (316, 165), 30, -1)
            cv2.circle(canvas, (290, 150), 16, round(128 + 100 * np.sin(t * 3)), -1)
            image = canvas
        large = QImage(image.data, 320, 180, image.strides[0], QImage.Format_Grayscale8).copy()
        small = large.scaled(160, 90)
        return small, large
    def sequence(wrapped=False, unrelated=False, static=False):
        result = []
        for index in range(240):
            t = index / 10
            small, large = frame(0 if static else t, wrapped, unrelated)
            result.append((100 + t + (1.4 if wrapped else 0), small, large if index % 10 == 0 else None))
        return result
    a, b = sequence(), sequence(wrapped=True)
    began = time.perf_counter()
    located = regions.locate_regions(a, b)
    assert located is not None, 'Find corresponding gameplay despite a shifted, scaled wrapper'
    media = import_module(module.__package__ + '.media')
    check_region_descriptor_cache(regions, media, a[0][1])
    focused, with_hashes = [], []
    for frames, crop in zip((a, b), located):
        descriptors = regions.region_samples(frames, crop)
        assert [(s.time, s.feature) for s in descriptors] == [
            (stamp, media.scene_feature(image, crop, (64, 24))) for stamp, image, _ in frames]
        samples = descriptors[::5]
        focused.append(samples)
        with_hashes.append([regions.Sample(stamp, *media.fingerprint(image, crop), sample.feature)
                            for (stamp, image, _), sample in zip(frames[::5], samples)])
    assert regions.match_scenes(*focused, focused=True) == regions.match_scenes(*with_hashes, focused=True)
    # The reference has already cut to a new shot that the delayed peer has yet to show.
    new_shot = rng.integers(0, 256, background.shape, dtype=np.uint8)
    image = QImage(new_shot.data, 320, 180, new_shot.strides[0], QImage.Format_Grayscale8).copy()
    ahead = a + [(124 + i / 10, image.scaled(160, 90), image if i % 10 == 0 else None)
                 for i in range(60)]
    assert regions.locate_regions(ahead, b) is not None, 'Earlier shared scenes can locate the game'
    result = regions.match_regions(a, b, located)
    assert result.refined and result.lag is not None and abs(result.lag - 1.4) < .11, result
    assert result.confidence >= .65 and result.regions
    cached = regions.match_regions(a, b, result.regions, result.lag)
    assert cached.lag is not None and abs(cached.lag - result.lag) < .11
    assert regions.match_regions(sequence(static=True), sequence(wrapped=True, static=True)).lag is None
    assert regions.match_regions(a, sequence(wrapped=True, unrelated=True), located).lag is None, 'The same game background is not enough to establish time'
    corners = ([], [])
    unrelated_bgs = [rng.integers(0, 256, background.shape, dtype=np.uint8) for _ in corners]
    for i in range(60):
        badge = rng.integers(0, 256, (30, 48), dtype=np.uint8)
        for clip, bg in zip(corners, unrelated_bgs):
            pixels = np.roll(bg, i, axis=1)
            pixels[:30, :48] = badge
            large = QImage(pixels.data, 320, 180, pixels.strides[0], QImage.Format_Grayscale8).copy()
            clip.append((i / 10, large.scaled(160, 90), large if i % 10 == 0 else None))
    assert regions.locate_regions(*corners) is None, 'A shared animated corner cannot locate the game'
    # Old common gameplay can establish geometry even after the feeds have cut away.
    slates = [a[:150], a[:150]]
    for i in range(150):
        badge = cv2.resize(rng.integers(0, 256, (6, 8), dtype=np.uint8), (48, 32),
                           interpolation=cv2.INTER_NEAREST)
        for clip, title in zip(slates, ('PAUSED', 'FINISHED')):
            pixels = np.full(background.shape, 128, np.uint8)
            cv2.putText(pixels, title, (86, 130), cv2.FONT_HERSHEY_SIMPLEX, .9, 220, 2)
            pixels[32:64, 48:96] = badge
            large = QImage(pixels.data, 320, 180, pixels.strides[0], QImage.Format_Grayscale8).copy()
            clip.append((115 + i / 10, large.scaled(160, 90), large if i % 10 == 0 else None))
    old_crops = regions.locate_regions(*slates)
    assert old_crops is not None, 'The two feeds shared the full game before the cut'
    for result_with_logo in (regions.match_regions(*slates), regions.match_regions(*slates, old_crops, 0.)):
        assert result_with_logo.lag is None and result_with_logo.mismatch_end is None, (
            'One shared moving badge on otherwise static slates cannot establish or contradict an offset',
            result_with_logo)
    from ddm import recording
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / 'region-capture.mkv'
        executable = recording.ffmpeg_path()
        subprocess.run([executable, '-hide_banner', '-loglevel', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'testsrc2=size=320x180:rate=20', '-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo',
            '-t', '12', '-c:v', 'libx264', '-preset', 'ultrafast', '-c:a', 'pcm_s16le', str(path)],
            check=True, capture_output=True, timeout=30, creationflags=recording._FFMPEG_FLAGS)
        command = media.decode_command
        def unpaced(*args, **kwargs):
            result = command(*args, **kwargs)
            index = result.index('-readrate')
            del result[index:index + 2]
            return result
        decoder = media.Decoder('offline-regions')
        try:
            with patch.object(media, 'decode_command', side_effect=unpaced):
                decoder._capture(executable, str(path), {})
            assert decoder.region_frames is None
            assert decoder.history.details and decoder.history.snapshots() and decoder.history.sequence
        finally:
            decoder.stop()
        decoder = media.Decoder('offline-regions', {'decorated_alignment': True})
        try:
            with patch.object(media, 'decode_command', side_effect=unpaced):
                decoder._capture(executable, str(path), {})
            assert len(decoder.region_frames) >= 80
            assert all(image.width() == 160 and image.height() == 90 for _stamp, image, _large in decoder.region_frames)
            assert sum(large is not None for _stamp, _image, large in decoder.region_frames) >= 10
            assert decoder.region_frames[0][1] != decoder.region_frames[-1][1], 'Retained gray images must own independent pixels'
        finally:
            decoder.stop()
    from PySide6.QtWidgets import QWidget
    from ddm import plugins
    with tempfile.TemporaryDirectory() as directory:
        host = QWidget()
        host.settings, host.rooms = {}, []
        manager = plugins.PluginManager(window=host, plugins_dir=directory)
        context = plugins.PluginContext(manager, 'regions_check')
        context.set_setting('decorated_alignment', True)
        viewer = module.Viewer(context, {})
        assert viewer.decorated_alignment
        try:
            for key, frames in (('1', a), ('2', b)):
                viewer.add_room(key)
                samples = regions.region_samples(frames, (0, 0, 1, 1))
                history = SimpleNamespace(lock=threading.RLock(), origin=100, details=samples,
                                          snapshots=lambda data=samples: data[::5])
                viewer.rows[key].decoder = SimpleNamespace(history=history, lock=threading.RLock(), region_frames=frames)
            captured = []
            viewer.results = SimpleNamespace(completed=SimpleNamespace(emit=lambda *args: captured.append(args)))
            viewer.running = True
            with patch.object(viewer, 'live_clock', return_value=124), patch.object(viewer, 'shifts', return_value={'1': 0, '2': 0}), \
                    patch.object(module.alignment_control, 'match_scenes', return_value=module.Match(None, 0, 'whole frame mismatch')), \
                    patch.object(module.alignment_control, 'refine_match', return_value=module.Match(None, 0, 'whole frame mismatch')):
                viewer.analyse()
                deadline = time.monotonic() + 5
                while not captured and time.monotonic() < deadline:
                    time.sleep(.01)
            assert captured and captured[0][2]['2'].regions, (captured, viewer.matching, viewer.alignment.reference)
            assert abs(captured[0][2]['2'].lag - 1.4) < .11
        finally:
            viewer.running = False
            for row in viewer.rows.values():
                row.decoder = None
            viewer.close()
            viewer.deleteLater()
            host.close()
    return {'passed': True, 'scaled_wrapper_delay': result.lag, 'static_rejected': True,
            'independent_gameplay_rejected': True, 'real_decoder_gray_history': True,
            'seconds': round(time.perf_counter() - began, 3)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', type=Path, required=True)
    args = parser.parse_args()
    sys.path[:0] = [str(args.host), str(Path(__file__).resolve().parents[1])]
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    from PySide6.QtWidgets import QApplication
    from plugins.match_sync import viewer as module
    app = QApplication([])
    print(check(module))


if __name__ == '__main__':
    main()
