"""Checks for the talker camera detector behind the automatic cropping switch."""
from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "match_sync_autocrop", ROOT / "plugins" / "match_sync" / "autocrop.py")
AUTOCROP = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = AUTOCROP
SPEC.loader.exec_module(AUTOCROP)


def picture(width=320, height=180, window=(60, 34, 200, 112), level=190):
    """A flat dark frame with one bright rectangle standing in for the window."""
    frame = np.full((height, width), 28, dtype=np.uint8)
    x, y, w, h = window
    frame[y:y + h, x:x + w] = level
    return frame


def overlap(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    left, top = max(ax, bx), max(ay, by)
    right, bottom = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    if right <= left or bottom <= top:
        return 0.0
    common = (right - left) * (bottom - top)
    return common / float(aw * ah + bw * bh - common)


class DetectorTests(unittest.TestCase):
    def test_no_frames_is_no_answer(self):
        self.assertEqual(AUTOCROP.detect([], faces=True), (None, 0.0))
        self.assertEqual(AUTOCROP.detect([None, None], faces=True), (None, 0.0))

    def test_a_flat_frame_has_no_camera_inside(self):
        flat = np.full((180, 320), 24, dtype=np.uint8)
        rect, confidence = AUTOCROP.detect([flat, flat.copy(), flat.copy()], faces=True)
        self.assertIsNone(rect)
        self.assertEqual(confidence, 0.0)

    def test_faces_can_be_switched_off(self):
        frame = picture()
        self.assertEqual(AUTOCROP.detect([frame], faces=False), (None, 0.0))

    def test_the_window_around_a_face_becomes_the_crop(self):
        frame = picture()
        face = (150.0, 74.0, 32.0, 32.0)
        with mock.patch.object(AUTOCROP, "_face_clusters",
                               lambda frames: [{"box": face, "frames": len(frames)}]):
            rect, confidence = AUTOCROP.detect([frame, frame.copy()], faces=True)
        self.assertIsNotNone(rect)
        found = (rect[0] * 320, rect[1] * 180, rect[2] * 320, rect[3] * 180)
        self.assertGreaterEqual(overlap(found, (60, 34, 200, 112)), 0.55)
        self.assertGreater(confidence, 0.0)
        self.assertLessEqual(confidence, 1.0)

    def test_the_confirmed_frames_raise_the_confidence(self):
        frame = picture()
        face = (150.0, 74.0, 32.0, 32.0)
        with mock.patch.object(AUTOCROP, "_face_clusters",
                               lambda frames: [{"box": face, "frames": len(frames)}]):
            _rect, twice = AUTOCROP.detect([frame, frame.copy()], faces=True)
            with mock.patch.object(AUTOCROP, "_face_clusters",
                                   lambda frames: [{"box": face, "frames": 1}]):
                _rect, once = AUTOCROP.detect([frame, frame.copy()], faces=True)
        self.assertGreater(twice, once)

    def test_a_half_outside_face_gives_no_box(self):
        frame = picture(width=64, height=64, window=(0, 0, 64, 64))
        face = (4.0, 4.0, 40.0, 40.0)
        with mock.patch.object(AUTOCROP, "_face_clusters",
                               lambda frames: [{"box": face, "frames": len(frames)}]):
            rect, _confidence = AUTOCROP.detect([frame], faces=True)
        self.assertIsNone(rect)


@unittest.skipIf(AUTOCROP.cv2 is None, "OpenCV required for crop resampling")
class InsetTests(unittest.TestCase):
    def test_find_window_before_small_face_on_different_edges(self):
        for x, y, w, h in [(0, 217, 169, 95), (0, 230, 130, 97), (832, 208, 128, 72),
                           (212, 461, 140, 79), (300, 0, 160, 90)]:
            with self.subTest(window=(x, y, w, h)):
                frame = picture(960, 540, (x, y, w, h))
                face = [(110., 60., 34., 42.)]
                with mock.patch.object(AUTOCROP, "_faces", return_value=face):
                    box, confidence = AUTOCROP.detect([frame] * 3, inset_only=True)
                self.assertIsNotNone(box)
                self.assertGreaterEqual(confidence, 2/3)
                self.assertGreater(overlap(box, (x/960, y/540, w/960, h/540)), .92)

    def test_confirmed_background_handles_head_turn_but_not_new_game_content(self):
        frame = picture(960, 540, (0, 216, 160, 90))
        saved = (0., .4, 160/960, 90/540)
        anchor = saved, AUTOCROP.inset_background(frame, saved)
        with mock.patch.object(AUTOCROP, "_faces", return_value=[]):
            self.assertEqual(AUTOCROP.detect([frame] * 3, inset_only=True, anchor=anchor), (saved, 1.))
            self.assertEqual(AUTOCROP.detect([frame] * 3, reference=frame, inset_only=True,
                                             anchor=anchor), (None, 0.))
            other = picture(960, 540, (0, 216, 160, 90), level=100)
            self.assertEqual(AUTOCROP.detect([other] * 3, inset_only=True, anchor=anchor), (None, 0.))

    def test_broadcast_copy_and_unframed_faces_are_ignored(self):
        frame = picture(960, 540, (832, 208, 128, 72))
        flat = np.full_like(frame, 55)
        with mock.patch.object(AUTOCROP, "_faces", return_value=[(104., 60., 30., 41.)]):
            self.assertEqual(AUTOCROP.detect([frame] * 3, reference=frame, inset_only=True), (None, 0.))
            self.assertEqual(AUTOCROP.detect([flat] * 3, inset_only=True), (None, 0.))

    def test_face_must_persist_inside_camera_and_not_be_a_portrait_pair(self):
        frame = picture(960, 540, (0, 216, 160, 90))
        face = (105., 60., 34., 42.)
        for results in [([face], [], []), ([face, (210., 58., 32., 40.)],) * 3]:
            with mock.patch.object(AUTOCROP, "_faces", side_effect=results):
                self.assertEqual(AUTOCROP.detect([frame] * 3, inset_only=True), (None, 0.))

    def test_same_side_shift_is_not_ignored_as_jitter(self):
        first, moved = (.85, .32, .15, .15), (.85, .36, .15, .15)
        _, pending = AUTOCROP.stable_change(first, None, moved, 1.)
        self.assertEqual(pending, moved)
        confirmed, _ = AUTOCROP.stable_change(first, pending, moved, 1.)
        np.testing.assert_allclose(confirmed, moved)
        self.assertEqual(AUTOCROP.stable_change(first, None, (.85, .323, .15, .15), 1.), (None, None))


class GeometryTests(unittest.TestCase):
    def test_a_crop_stays_inside_the_picture(self):
        rect = AUTOCROP.clamp((-0.4, -0.2, 1.6, 1.4))
        self.assertGreaterEqual(rect[0], 0.0)
        self.assertGreaterEqual(rect[1], 0.0)
        self.assertLessEqual(rect[0] + rect[2], 1.0001)
        self.assertLessEqual(rect[1] + rect[3], 1.0001)

    def test_a_tiny_crop_is_widened_to_the_minimum(self):
        x, y, w, h = AUTOCROP.clamp((0.4, 0.4, 0.001, 0.001))
        self.assertGreaterEqual(w, AUTOCROP.MIN_WIDTH - 1e-6)
        self.assertGreaterEqual(h, AUTOCROP.MIN_HEIGHT - 1e-6)

    def test_the_border_score_needs_three_sides(self):
        frame = picture()
        inside = (60.0 / 320, 40.0 / 180, 190.0 / 320, 100.0 / 180)
        hugging = (0.0, 40.0 / 180, 190.0 / 320, 100.0 / 180)
        self.assertGreater(AUTOCROP._border_score(frame, inside), 0.0)
        self.assertGreaterEqual(AUTOCROP._border_score(frame, hugging), 0.0)

    def test_the_seed_follows_the_face_and_stays_inside(self):
        rect = AUTOCROP._seed((300.0, 10.0, 30.0, 30.0), 3.6, 1.0, 320.0, 180.0)
        self.assertIsNotNone(rect)
        self.assertGreaterEqual(rect[0], 0.0)
        self.assertGreaterEqual(rect[1], 0.0)
        self.assertLessEqual(rect[0] + rect[2], 1.0001)
        self.assertLessEqual(rect[1] + rect[3], 1.0001)
        self.assertGreaterEqual(rect[2], AUTOCROP.MIN_WIDTH)

    def test_a_wider_face_means_a_larger_window(self):
        small = AUTOCROP._seed((40.0, 40.0, 20.0, 20.0), 3.6, 1.0, 320.0, 180.0)
        large = AUTOCROP._seed((40.0, 40.0, 40.0, 40.0), 3.6, 1.0, 320.0, 180.0)
        self.assertGreater(large[2] * large[3], small[2] * small[3])

    def test_missing_host_model_falls_back_to_cascades(self):
        with mock.patch.object(AUTOCROP, "cv2", mock.Mock()), \
                mock.patch.object(AUTOCROP, "_model", None), \
                mock.patch.object(AUTOCROP, "_load_yunet", side_effect=FileNotFoundError), \
                mock.patch.object(AUTOCROP, "_cascades", return_value=[mock.Mock()]):
            self.assertTrue(AUTOCROP.available())

    def test_missing_model_and_opencv_are_not_fatal(self):
        frame = picture(960, 540, (0, 216, 160, 90))
        with mock.patch.object(AUTOCROP, "cv2", None), \
                mock.patch.object(AUTOCROP, "_saved_cascades", None):
            self.assertFalse(AUTOCROP.available())
            for inset in (False, True):
                self.assertEqual(AUTOCROP.detect([frame] * 3, inset_only=inset), (None, 0.))

    @unittest.skipIf(AUTOCROP.cv2 is None, "OpenCV required for color conversion")
    def test_host_model_without_haar_ignores_scoreboard_and_title_strip(self):
        gray = picture(960, 540, (800, 138, 160, 135), level=210)
        gray[273:299, 800:] = 10
        gray[299:, 800:] = 140
        detector = mock.Mock()
        detector.detect.return_value = (1, np.array([[861, 179, 34, 43], [25, 313, 14, 17]]))
        with mock.patch.object(AUTOCROP, "_model", detector), \
                mock.patch.object(AUTOCROP, "_cascades", side_effect=AssertionError):
            self.assertEqual(len(AUTOCROP._faces(gray)), 1)
            rect, confidence = AUTOCROP.detect([gray] * 3)
        self.assertGreater(overlap(rect, (800/960, 138/540, 160/960, 135/540)), .9)
        self.assertEqual(confidence, 1.)

    def test_shared_broadcast_face_is_not_a_commentator(self):
        gray = picture(960, 540, (350, 410, 180, 110))
        with mock.patch.object(AUTOCROP, "_yunet", return_value=mock.Mock()), \
                mock.patch.object(AUTOCROP, "_faces", return_value=[(430, 450, 31, 36)]):
            self.assertEqual(AUTOCROP.detect([gray] * 3, reference=gray), (None, 0.))

    def test_first_acquisition_and_later_move_have_different_confirmation_rules(self):
        left, right = (.05, .2, .2, .3), (.8, .2, .2, .3)
        self.assertEqual(AUTOCROP.stable_change(AUTOCROP.FULL, None, left, 2/3), (left, None))
        self.assertEqual(AUTOCROP.stable_change(left, None, right, 1.), (None, right))
        moved, pending = AUTOCROP.stable_change(left, right, right, 1.)
        np.testing.assert_allclose(moved, right, atol=1e-9)
        self.assertIsNone(pending)


if __name__ == "__main__":
    unittest.main()
