"""Recognition receives original pre-onset audio without crossing caption or source boundaries."""
from pathlib import Path
import sys
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'plugins/live_translate'))
from options import Options
from protocol import AudioGate, HEADER, MAX_PENDING
from speech_pipeline import SpeechPipeline


class OnsetTests(unittest.TestCase):
    def setUp(self):
        self.vad = Mock()
        self.vad.empty.return_value = True
        self.vad.is_speech_detected.return_value = False
        self.pipeline = SpeechPipeline(Options(), np, self.vad, None, threading.Lock(), None)

    def test_draft_and_final_restore_original_samples_once_and_respect_previous_end(self):
        audio = np.arange(64000, dtype=np.float32)
        self.pipeline.feed(audio[:4800])
        self.pipeline.feed(audio[4800:16000])
        self.vad.is_speech_detected.return_value = True
        self.vad.current_segment = SimpleNamespace(start=8000, samples=audio[8000:32000])
        draft, = self.pipeline.feed(audio[16000:32000])
        self.assertEqual(draft.start, 1600)
        np.testing.assert_array_equal(draft.samples, audio[1600:32000])
        self.vad.empty.side_effect = [False, True]
        self.vad.front = self.vad.current_segment
        self.vad.is_speech_detected.return_value = False
        final, = self.pipeline.feed(audio[32000:33000])
        self.assertEqual(final.segment_id, draft.segment_id)
        self.assertEqual(final.start, draft.start)
        np.testing.assert_array_equal(final.samples, draft.samples)
        self.vad.empty.side_effect = None
        self.pipeline.feed(audio[33000:48000])
        self.vad.empty.side_effect = [False, True]
        self.vad.front = SimpleNamespace(start=34000, samples=audio[34000:64000])
        following, = self.pipeline.feed(audio[48000:])
        self.assertEqual(following.start, 32000)
        np.testing.assert_array_equal(following.samples, audio[32000:])

    def test_reset_clears_old_room_audio_and_history_does_not_grow(self):
        for _ in range(24):
            self.pipeline.feed(np.ones(16000, dtype=np.float32))
        self.assertLessEqual(sum(len(p) for _, p in self.pipeline.segments.audio_history), 8 * 16000)
        self.pipeline.reset()
        self.assertFalse(self.pipeline.segments.audio_history)
        self.vad.empty.side_effect = [False, True]
        self.vad.front = SimpleNamespace(start=100, samples=np.zeros(20000, dtype=np.float32))
        final, = self.pipeline.feed(np.zeros(20100, dtype=np.float32))
        self.assertEqual(final.start, 0)
        self.assertEqual(len(final.samples), 20100)
        self.assertFalse(np.any(final.samples))

    def test_media_time_excludes_asr_preroll_and_reanchors_after_resets(self):
        samples = np.zeros(32000, np.float32)
        with patch('recognition.recognize', return_value='こんにちは。'):
            for origin in (0, 160000, 0):
                self.pipeline.reset()
                self.vad.empty.side_effect = [False, True]
                self.vad.front = SimpleNamespace(start=8000, samples=samples[8000:])
                final, = self.pipeline.feed(samples, first_sample=origin)
                result = self.pipeline.process(final, lambda: True)
                self.assertEqual(result['speech_pts'], origin / 16000 + .5)
                self.assertEqual(result['audio_start'], .1)

    def test_drafts_continue_until_last_cycle_then_full_final_arrives(self):
        audio = np.arange(96000, dtype=np.float32)
        segments = self.pipeline.segments
        draft, = segments.accept(0, audio[:38400], finished=False, now=0)
        self.assertFalse(draft.final)
        self.assertEqual(segments.accept(0, audio[:80000], finished=False, now=1), [])
        self.assertEqual(segments.accept(0, audio[:95800], finished=True, now=2), [])
        final, = segments.accept(0, audio, finished=True, now=2.1)
        self.assertTrue(final.final)
        np.testing.assert_array_equal(final.samples, audio)

    def test_transient_backlog_is_accepted_and_sustained_backlog_still_resets(self):
        gate = AudioGate()
        chunk = bytes(1600)
        self.assertIsNotNone(gate.frame(chunk, 80000))
        self.assertIsNone(gate.frame(chunk, MAX_PENDING))
        size, reset = HEADER.unpack_from(gate.frame(chunk, 0))
        self.assertEqual(size, len(chunk))
        self.assertTrue(reset)

    def test_irregular_pipe_reads_reach_vad_as_identical_windows_and_reset_discards_remainder(self):
        audio = np.arange(42000, dtype=np.float32)
        chunks = ([512], [4096], [3, 1001, 128, 7349, 22])
        for sizes in chunks:
            with self.subTest(sizes=sizes):
                self.pipeline.reset()
                self.vad.accept_waveform.reset_mock()
                cursor = index = 0
                while cursor < len(audio):
                    size = sizes[index % len(sizes)]
                    self.pipeline.feed(audio[cursor:cursor + size])
                    cursor += size
                    index += 1
                frames = [call.args[0] for call in self.vad.accept_waveform.call_args_list]
                self.assertTrue(all(len(frame) == 512 for frame in frames))
                np.testing.assert_array_equal(np.concatenate(frames + [self.pipeline.vad_tail]), audio)

    def test_only_matching_final_boundary_retracts_unconfirmed_draft_tail(self):
        segments = self.pipeline.segments
        audio = np.arange(50000, dtype=np.float32)
        segments.remember(audio)
        draft, = segments.accept(8000, audio[8000:36000], finished=False, now=0)
        self.assertEqual(segments.accept(9000, audio[9000:30000], finished=True, now=.1), [])
        np.testing.assert_array_equal(segments.samples, audio[8000:36000])
        first, = segments.accept(8000, audio[8000:29000], finished=True, now=.3)
        self.assertEqual(first.segment_id, draft.segment_id)
        np.testing.assert_array_equal(first.samples, audio[1600:29000])
        second, = segments.accept(30000, audio[30000:], finished=True, now=.4)
        self.assertEqual(second.start, 29000)
        np.testing.assert_array_equal(second.samples, audio[29000:])


if __name__ == '__main__':
    unittest.main()
