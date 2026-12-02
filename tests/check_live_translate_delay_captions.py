"""Schedule recognition and translation against the delayed audio clock."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'plugins/live_translate'))
from caption_progress import CaptionProgress
from delay_captions import DelayedCaptions


def source(segment, pts, text):
    return dict(event='caption', phase='final', segment_id=segment, revision=2, text=text, speech_pts=pts)


class DelayedCaptionTests(unittest.TestCase):
    def setUp(self):
        self.timing = DelayedCaptions()
        self.progress = CaptionProgress()

    def display(self, position):
        pair = None
        for row in self.timing.poll(position):
            value = self.progress.accept(row)
            if value:
                pair = value
        return pair

    def test_ahead_of_playback_merges_previews_with_the_correct_utterance(self):
        first = source(1, 10, '最初')
        second = source(2, 11, '次')
        for row in (first, second, dict(first, event='translation_partial', translated='第'),
                    dict(first, event='translation', translated='第一')):
            self.timing.add(row)
        self.assertIsNone(self.display(9.9))
        self.assertEqual(self.display(10), ('最初', '第一'))
        self.assertIsNone(self.display(10.5))
        self.assertEqual(self.display(11), ('次', ''))
        self.timing.add(dict(first, event='translation', translated='过时'))
        self.assertIsNone(self.display(11.1))
        for word in ('下', '下一个'):
            self.timing.add(dict(second, event='translation_partial', translated=word))
            self.assertEqual(self.display(11.2), ('次', word + ' …'))
        self.timing.add(dict(second, event='translation', translated='下一个。'))
        self.assertEqual(self.display(11.3), ('次', '下一个。'))

    def test_pause_then_resume_and_source_clock_restart(self):
        for number in range(1, 6):
            row = source(number, float(number), str(number))
            self.timing.add(row)
            self.timing.add(dict(row, event='translation', translated=str(number)))
        self.assertIsNone(self.display(0))
        self.assertEqual(self.display(3.5), ('3', '3'))
        self.assertIsNone(self.display(3.5))
        self.timing.reset()
        self.progress.reset()
        self.assertIsNone(self.display(10))
        self.timing.add(source(1, 0, '新来源'))
        self.assertEqual(self.display(0), ('新来源', ''))

    def test_music_and_audio_gap_are_delivered_at_their_own_time(self):
        first = source(1, 2, '最初')
        self.timing.add(first)
        gap = dict(event='audio_gap', speech_pts=3)
        marker = dict(event='caption_reset', speech_pts=7, text='♪')
        self.timing.add(gap)
        self.timing.add(marker)
        self.assertEqual(self.timing.poll(3), [first, gap])
        late = dict(first, event='translation', translated='第一')
        self.timing.add(late)
        self.assertEqual(self.timing.poll(4), [late])
        self.assertEqual(self.timing.poll(7), [marker])
        self.timing.add(late)
        self.assertEqual(self.timing.poll(8), [])

    def test_a_newer_suppressed_draft_does_not_discard_translation_of_visible_final(self):
        first = source(1, 2., '一')
        self.timing.add(first)
        self.assertEqual(self.display(2), ('一', ''))
        self.timing.add(dict(event='draft', phase='draft', revision=1, segment_id=2, speech_pts=3., text='二'))
        self.assertIsNone(self.display(3))
        self.timing.add(dict(first, event='translation', translated='第一句'))
        self.assertEqual(self.display(3.1), ('一', '第一句'))

    def test_reset_at_equal_pts_separates_reused_segment_numbers_and_late_translation(self):
        first = source(1, 3., '旧')
        reset = dict(event='caption_reset', text='', speech_pts=3., caption_generation=1)
        fresh = dict(source(1, 3., '新'), caption_generation=1)
        self.timing.add(first)
        self.timing.add(reset)
        self.timing.add(fresh)
        self.timing.add(dict(first, event='translation', translated='上一轮'))
        pending = self.timing.poll(3.)
        self.assertEqual([row['event'] for row in pending], ['caption', 'translation', 'caption_reset', 'caption'])
        for row in pending:
            if row['event'] == 'caption_reset':
                self.progress.reset()
            else:
                self.progress.accept(row)
        self.timing.add(dict(first, event='translation', translated='旧轮迟到'))
        self.assertIsNone(self.display(3.1))
        self.timing.add(dict(fresh, event='translation_partial', translated='正'))
        self.assertEqual(self.display(3.2), ('新', '正 …'))


if __name__ == '__main__':
    unittest.main()
