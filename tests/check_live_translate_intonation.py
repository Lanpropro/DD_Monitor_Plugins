"""Functional checks of final punctuation on controlled, 16-kHz pitch curves."""
import sys
from pathlib import Path
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'plugins/live_translate'))
from japanese_intonation import restore_negative_question


def waveform(semitones, *, gliding=True):
    samples = 3200
    change = np.linspace(0, semitones, samples)
    if not gliding:
        change[:samples // 2] = 0
        change[samples // 2:] = semitones
    frequency = np.r_[np.full(4000, 220.), 220 * np.exp2(change / 12)]
    signal = .2 * np.sin(np.cumsum(frequency) * (2 * np.pi / 16000))
    return np.r_[signal, np.zeros(2400)].astype(np.float32)


class IntonationTests(unittest.TestCase):
    def test_voiced_rise_modifies_only_terminal_punctuation(self):
        for text in ('重くない。', '高くない', '本物じゃない.'):
            with self.subTest(text=text):
                self.assertEqual(restore_negative_question(text, waveform(6), np, '日语'),
                                 text.rstrip('。.') + '？')

    def test_real_negative_forms_remain_negative_on_flat_or_falling_pitch(self):
        for semitones in (0, -6, 1):
            for text in ('良くない。', '欲しくない。', '本物じゃない。'):
                with self.subTest(semitones=semitones, text=text):
                    self.assertEqual(restore_negative_question(text, waveform(semitones), np, 'Japanese'), text)

    def test_unvoiced_short_and_octave_jump_are_insufficient(self):
        for audio in (np.zeros(1000), np.zeros(16000), waveform(12, gliding=False)):
            self.assertEqual(restore_negative_question('高くない。', audio, np, '日语'), '高くない。')

    def test_long_vad_tail_is_accepted_only_if_quiet_after_the_last_syllable(self):
        quiet = np.r_[waveform(6), np.zeros(6400)]
        self.assertEqual(restore_negative_question('高くない。', quiet, np, '日语'), '高くない？')
        trailing_noise = quiet.copy()
        trailing_noise[-2000:-1600] = .15 * np.random.default_rng(0).standard_normal(400)
        for ending in (trailing_noise, np.r_[waveform(6), np.zeros(14400)],
                       np.r_[waveform(6), waveform(-2), np.zeros(6400)]):
            self.assertEqual(restore_negative_question('高くない。', ending, np, '日语'), '高くない。')

    def test_rise_leaves_other_endings_languages_and_explicit_marks_alone(self):
        for text, language in (('良くない！', '日语'), ('良くない？', '日语'), ('良い。', '日语'),
                               ('詳しくないんだよね。', '日语'), ('行かない。', '日语'), ('良くない。', '英语')):
            self.assertEqual(restore_negative_question(text, waveform(6), np, language), text)


if __name__ == '__main__':
    unittest.main()
