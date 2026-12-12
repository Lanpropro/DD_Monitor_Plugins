"""Audio-boundary, draft/final and stale-caption functional regression."""
from pathlib import Path
import sys
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'plugins/live_translate'))
from speech_segments import SpeechSegments
from caption_progress import CaptionProgress
from options import Options
from speech_pipeline import SpeechPipeline


class SpeechSegmentTests(unittest.TestCase):
    def test_short_fragment_waits_for_continuation_and_retains_the_gap(self):
        segments = SpeechSegments(np)
        first = np.ones(6400, dtype=np.float32)
        draft, = segments.accept(0, first, finished=True, now=0)
        self.assertFalse(draft.final)
        self.assertEqual(segments.poll(0.9), [])
        final, = segments.accept(9600, np.full(16000, 2, dtype=np.float32), finished=True, now=0.9)
        self.assertTrue(final.final)
        self.assertEqual(final.segment_id, draft.segment_id)
        np.testing.assert_array_equal(final.samples[:6400], first)
        np.testing.assert_array_equal(final.samples[6400:9600], np.zeros(3200))
        np.testing.assert_array_equal(final.samples[9600:], np.full(16000, 2))

    def test_short_fragment_finalizes_within_hold_limit_even_without_new_pcm(self):
        segments = SpeechSegments(np)
        draft, = segments.accept(0, np.ones(6400), finished=True, now=10)
        final, = segments.poll(11)
        self.assertTrue(final.final)
        self.assertEqual(final.segment_id, draft.segment_id)
        self.assertGreater(final.revision, draft.revision)
        self.assertEqual(segments.poll(30), [])

    def test_forced_cut_prefers_a_pause_and_carries_every_boundary_sample_once(self):
        segments = SpeechSegments(np)
        audio = np.ones(96000, dtype=np.float32)
        audio[72000:75200] = 0
        final, = segments.accept(0, audio, finished=False, now=0)
        self.assertTrue(final.final)
        self.assertGreaterEqual(len(final.samples), 72000)
        self.assertLessEqual(len(final.samples), 75200)
        # Repeated VAD snapshots include already committed samples.
        continuation = np.concatenate((audio, np.full(8000, 2, dtype=np.float32)))
        segments.accept(0, continuation, finished=False, now=0.5)
        tail, = segments.poll(1.5)
        np.testing.assert_array_equal(np.concatenate((final.samples, tail.samples)), continuation)
        self.assertEqual(tail.start, len(final.samples))
        self.assertGreater(tail.segment_id, final.segment_id)

    def test_continuous_speech_is_bounded_and_drafts_are_spaced(self):
        segments = SpeechSegments(np)
        jobs = []
        for size in range(3200, 112001, 3200):
            jobs += segments.accept(0, np.ones(size), finished=False, now=size / 16000)
        finals = [job for job in jobs if job.final]
        self.assertEqual(len(finals), 1)
        self.assertLessEqual(len(finals[0].samples), 96000)
        drafts = [job for job in jobs if not job.final and job.segment_id == finals[0].segment_id]
        self.assertLessEqual(len(drafts), 5)
        self.assertLessEqual(len(segments.samples), 96000)

    def test_reset_discards_pending_audio_and_rejects_no_new_source_audio(self):
        segments = SpeechSegments(np)
        segments.accept(5000, np.ones(6400), finished=True, now=0)
        segments.reset()
        self.assertEqual(segments.poll(2), [])
        result, = segments.accept(0, np.full(24000, 2), finished=True, now=3)
        self.assertTrue(result.final)
        self.assertEqual(result.start, 0)
        np.testing.assert_array_equal(result.samples, np.full(24000, 2))

    def test_completed_vad_snapshot_finalizes_an_unchanged_draft(self):
        segments = SpeechSegments(np)
        audio = np.ones(24000)
        draft, = segments.accept(0, audio, finished=False, now=0)
        final, = segments.accept(0, audio, finished=True, now=0.4)
        self.assertFalse(draft.final)
        self.assertTrue(final.final)
        np.testing.assert_array_equal(draft.samples, final.samples)


class SpeechPipelineTests(unittest.TestCase):
    def make_pipeline(self):
        self.translator = SimpleNamespace(run=Mock(return_value=('译文', '')), reset=Mock())
        return SpeechPipeline(Options(), np, Mock(), object(), threading.Lock(), self.translator)

    def finish_after_draft(self, pipeline, draft, size=32000, start=0, final_size=None):
        pipeline.segments.remember(np.ones(size))
        first, = pipeline.segments.accept(start, np.ones(size), finished=False, now=0)
        with patch('recognition.recognize', return_value=draft):
            pipeline.process(first, lambda: True)
        vad = pipeline.vad
        vad.empty.side_effect = [False, True]
        vad.is_speech_detected.return_value = False
        vad.front = SimpleNamespace(start=start, samples=np.ones(final_size or size))
        with patch('speech_pipeline.time.monotonic', return_value=1):
            return pipeline.feed(np.ones(512))

    def test_recent_korean_connective_keeps_one_utterance_across_a_brief_pause(self):
        pipeline = self.make_pipeline()
        pipeline.options = Options(source_language='韩语')
        self.assertEqual(self.finish_after_draft(pipeline, '비가 많이 오는데.'), [])
        pipeline.translator.run.assert_not_called()
        self.assertEqual(pipeline.segments.poll(1.99), [])
        final, = pipeline.segments.accept(44000, np.ones(24000), finished=True, now=1.99)
        self.assertEqual((final.start, len(final.samples), final.reason), (0, 68000, 'pause'))
        self.assertEqual(final.segment_id, pipeline.cached[0][0])
        self.assertTrue(final.final)
        with patch('recognition.recognize', return_value='비가 많이 오는데 우산 있나요?'):
            result = pipeline.process(final, lambda: True)
        pipeline.translator.run.assert_called_once_with('비가 많이 오는데 우산 있나요?')
        self.assertEqual(result['audio_seconds'], 4.25)
        self.assertEqual(pipeline.segments.poll(4), [])

    def test_korean_continuation_has_a_deadline_even_if_vad_retracts_or_extends(self):
        for delta in (-2000, 0, 2000):
            pipeline = self.make_pipeline()
            pipeline.options = Options(source_language='Korean')
            end = 32000 + delta
            self.assertEqual(self.finish_after_draft(pipeline, '어떻게 하는지.', final_size=end), [])
            final, = pipeline.segments.poll(2)
            self.assertTrue(final.final)
            self.assertEqual((final.reason, len(final.samples)), ('hold_limit', end))
            self.assertEqual(pipeline.segments.poll(3), [])

    def test_complete_stale_long_and_non_korean_drafts_do_not_defer_a_pause(self):
        for language, draft, size, end in (
            ('韩语', '언제 오는데?', 32000, 32000),
            ('韩语', '바로 갈게요.', 32000, 32000),
            ('韩语', '가려고.', 32000, 48000),
            ('韩语', '가려고.', 64000, 64000),
            ('日语', '가려고.', 32000, 32000),
        ):
            with self.subTest(language=language, draft=draft, end=end):
                pipeline = self.make_pipeline()
                pipeline.options = Options(source_language=language)
                final, = self.finish_after_draft(pipeline, draft, size=size, final_size=end)
                self.assertEqual(final.reason, 'pause')
                self.assertTrue(final.final)

    def test_short_answer_after_a_connector_does_not_reuse_the_previous_draft(self):
        pipeline = self.make_pipeline()
        pipeline.options = Options(source_language='韩语')
        self.assertEqual(self.finish_after_draft(pipeline, '오늘 가는데.'), [])
        self.assertEqual(pipeline.segments.accept(38000, np.ones(4500), finished=False, now=1.6), [])
        pipeline.vad.empty.side_effect = [False, True]
        pipeline.vad.front = SimpleNamespace(start=38000, samples=np.ones(3200))
        with patch('speech_pipeline.time.monotonic', return_value=1.95):
            final, = pipeline.feed(np.ones(512))
        self.assertEqual((final.reason, len(final.samples)), ('pause', 41200))
        self.assertEqual(pipeline.segments.poll(3), [])

    def test_deferred_korean_speech_does_not_cross_reset_or_long_gap(self):
        for reset in (False, True):
            pipeline = self.make_pipeline()
            pipeline.options = Options(source_language='韩语')
            self.assertEqual(self.finish_after_draft(pipeline, '시작하려고.'), [])
            if reset:
                pipeline.reset()
            jobs = pipeline.segments.accept(49000, np.ones(24000), finished=True, now=1.8)
            self.assertEqual([job.reason for job in jobs], ['pause'] if reset else ['gap', 'pause'])
            self.assertEqual(len(jobs[-1].samples), 24000)

    def test_capped_korean_decode_includes_quiet_pcm_without_changing_cut_or_other_languages(self):
        for language in ('韩语', '日语'):
            pipeline = self.make_pipeline()
            pipeline.options = Options(source_language=language)
            signal = np.ones(108800, dtype=np.float32)
            signal[8000:15360] = .003
            for chunk in np.array_split(signal, 34):
                pipeline.segments.remember(chunk)
            pipeline.segments.accept(1600, signal[1600:8000], finished=True, now=0)
            job, = pipeline.segments.accept(15360, signal[15360:], finished=False, now=1)
            self.assertEqual(job.reason, 'max_wait')
            self.assertEqual(job.start, 0)
            self.assertEqual(len(job.samples), 97600)
            with patch('recognition.recognize', return_value='speech') as decode:
                pipeline.process(job, lambda: True)
            captured = decode.call_args.args[1]
            expected = signal[:97600] if language == '韩语' else job.samples
            np.testing.assert_array_equal(captured, expected)
            np.testing.assert_array_equal(job.samples[8000:15360], 0)
            pipeline.segments.reset()
            self.assertIs(pipeline.segments.captured_samples(job), job.samples)

    def test_short_tail_after_forced_cut_can_continue_but_is_not_decoded_in_isolation(self):
        for continuation in (False, True):
            pipeline = self.make_pipeline()
            first, = pipeline.segments.accept(0, np.ones(96544), finished=False, now=0)
            self.assertEqual(first.reason, 'max_wait')
            if continuation:
                tail, = pipeline.segments.accept(96544, np.ones(23808), finished=True, now=.5)
                self.assertEqual(len(tail.samples), 24352)
            else:
                tail, = pipeline.segments.poll(1.1)
                self.assertEqual(len(tail.samples), 544)
            with patch('recognition.recognize', return_value='speech') as decode:
                result = pipeline.process(tail, lambda: True)
            self.assertEqual(result is not None, continuation)
            self.assertEqual(decode.called, continuation)
            self.assertEqual(self.translator.run.called, continuation)

    def test_continuation_preserves_vad_onset_after_a_forced_cut(self):
        pipeline = self.make_pipeline()
        pipeline.options = Options(source_language='韩语')
        segments = pipeline.segments
        segments.remember(np.ones(96000, dtype=np.float32))
        segments.accept(0, np.ones(544), finished=True, now=0)
        final, = segments.accept(1792, np.ones(94208), finished=False, now=.2)
        self.assertEqual(final.reason, 'max_wait')
        with patch('recognition.recognize', return_value='speech') as decode:
            pipeline.process(final, lambda: True)
        self.assertIs(decode.call_args.args[1], final.samples)

    def test_short_tail_revised_by_vad_never_starts_a_second_decode(self):
        pipeline = self.make_pipeline()
        pipeline.segments.accept(0, np.ones(96544), finished=False, now=0)
        draft, = pipeline.segments.accept(0, np.ones(97280), finished=True, now=.1)
        tail, = pipeline.segments.poll(1.2)
        with patch('recognition.recognize') as decode:
            for job in (draft, tail):
                self.assertIsNone(pipeline.process(job, lambda: True))
        decode.assert_not_called()

    def test_draft_never_calls_translation_and_final_reuses_identical_asr(self):
        pipeline = self.make_pipeline()
        draft, = pipeline.segments.accept(0, np.ones(6400), finished=True, now=0)
        final, = pipeline.segments.poll(1)
        with patch('recognition.recognize', return_value='原文') as recognize:
            first = pipeline.process(draft, lambda: True)
            self.assertEqual(first['phase'], 'draft')
            self.translator.run.assert_not_called()
            second = pipeline.process(final, lambda: True)
            self.assertEqual(second['phase'], 'final')
            self.translator.run.assert_called_once_with('原文')
            recognize.assert_called_once()

    def test_source_change_during_decode_prevents_translation_and_caption(self):
        pipeline = self.make_pipeline()
        job, = pipeline.segments.accept(0, np.ones(24000), finished=True, now=0)
        active = [True]
        def decode(*_args):
            active[0] = False
            return '旧原文'
        with patch('recognition.recognize', side_effect=decode):
            self.assertIsNone(pipeline.process(job, lambda: active[0]))
        self.translator.run.assert_not_called()
        pipeline.reset()
        self.assertIsNone(pipeline.cached)
        self.translator.reset.assert_called_once()


class CaptionProgressTests(unittest.TestCase):
    def test_translation_only_updates_its_visible_final_even_during_next_draft(self):
        state = CaptionProgress()
        first = dict(phase='final', segment_id=1, revision=2, text='第一句', translated='')
        update = dict(first, event='translation', translated='第一句译文')
        self.assertEqual(state.accept(first), ('第一句', ''))
        self.assertEqual(state.accept(dict(phase='draft', segment_id=2, revision=1, text='下句')), ())
        self.assertEqual(state.accept(update), ('第一句', '第一句译文'))
        self.assertIsNone(state.accept(dict(update, revision=1)))
        state.accept(dict(first, segment_id=2))
        self.assertIsNone(state.accept(update))
        state.reset()
        self.assertIsNone(state.accept(update))

    def test_original_mode_displays_next_draft_without_translation(self):
        state = CaptionProgress()
        state.accept(dict(phase='final', segment_id=1, revision=1, text='一句'))
        self.assertEqual(state.accept(dict(phase='draft', segment_id=2, revision=1, text='二句'),
                                      original_only=True), ('二句 …', ''))

    def test_next_source_draft_can_replace_a_completed_pair_without_its_translation(self):
        state = CaptionProgress()
        self.assertEqual(state.accept(dict(phase='final', segment_id=1, revision=2,
                                           text='原文一', translated='译文一')), ('原文一', '译文一'))
        self.assertEqual(state.accept(dict(phase='draft', segment_id=2, revision=1,
                                           text='原文二')), ('原文二 …', ''))
        self.assertEqual(state.accept(dict(phase='final', segment_id=2, revision=2,
                                           text='完整原文二', translated='译文二')), ('完整原文二', '译文二'))
        for result in (dict(phase='draft', segment_id=2, revision=3, text='迟到草稿'),
                       dict(phase='draft', segment_id=1, revision=9, text='旧句'),
                       dict(phase='final', segment_id=2, revision=1, text='旧修订')):
            self.assertIsNone(state.accept(result))

    def test_clear_discards_translation_and_sequence_for_new_source(self):
        state = CaptionProgress()
        state.accept(dict(phase='final', segment_id=9, revision=1, text='旧源', translated='旧译文'))
        state.reset()
        self.assertEqual(state.accept(dict(phase='draft', segment_id=1, revision=1, text='新源')), ('新源 …', ''))

    def test_preview_withdrawal_and_final_only_update_their_own_revision(self):
        state = CaptionProgress()
        caption = dict(phase='final', segment_id=2, revision=2, text='今日は行くつもりはない。')
        preview = dict(caption, event='translation_partial', translated='今天')
        done = dict(preview, event='translation', translated='今天没打算去。')
        state.accept(caption)
        self.assertIsNone(state.accept(dict(preview, revision=1)))
        self.assertEqual(state.accept(preview), (caption['text'], '今天 …'))
        self.assertEqual(state.accept(dict(preview, translated='')), (caption['text'], ''))
        self.assertEqual(state.accept(done), (caption['text'], '今天没打算去。'))
        self.assertIsNone(state.accept(preview))
        state.accept(dict(phase='draft', segment_id=3, revision=1, text='次は'))
        self.assertEqual(state.accept(dict(phase='final', event='quality_review', segment_id=3, revision=2)),
                         (caption['text'], '今天没打算去。'))
        state.reset()
        self.assertIsNone(state.accept(done))

    def test_audio_gap_discards_only_unfinished_recognition(self):
        state = CaptionProgress()
        gap = dict(event='audio_gap')
        draft = dict(phase='draft', segment_id=1, revision=1, text='今は')
        state.accept(draft)
        self.assertEqual(state.accept(gap), ('', ''))
        final = dict(event='caption', segment_id=2, revision=2, text='行かないよ。')
        state.accept(final)
        state.accept(dict(final, event='translation_partial', translated='我'))
        self.assertEqual(state.accept(gap), ())
        done = dict(final, event='translation', translated='我不去。')
        self.assertEqual(state.accept(done), (final['text'], done['translated']))
        state.accept(dict(draft, segment_id=3))
        self.assertEqual(state.accept(gap), (final['text'], done['translated']))


if __name__ == '__main__':
    unittest.main()
