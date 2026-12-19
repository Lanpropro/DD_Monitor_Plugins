"""Isolated ASR cue styling, scope, timing and rendered pixels."""
from copy import deepcopy
import sys
import unittest

from check_ddcut_ranges_chat import app, args, remainder
from PySide6.QtCore import Qt
from ddm import theme
from ddcut_ranges_test import project, subtitles
from ddcut_ranges_test.project_transcription import apply_transcript
from ddcut_ranges_test.subtitle_render import SubtitleGraphics
from ddcut_ranges_test.subtitle_style_panel import SubtitleStyleControls


class CaptionStyleTests(unittest.TestCase):
    def setUp(self):
        self.data = project.new_project(free_tracks=True)
        project.add_layer(self.data, 'text', 0)
        self.rows = [dict(start=0, end=1, text='字幕 A'), dict(start=1, end=2, text='字幕 B')]
        self.assertEqual(apply_transcript(self.data, self.rows), 2)
        self.first, self.second = self.data['subtitles']

    def test_per_cue_style_survives_edits_and_all_updates_only_the_requested_fields(self):
        self.assertEqual(self.data['subtitle_style'], subtitles.ASR_STYLE)
        key = self.first['id']
        subtitles.set_style(self.data, dict(size=91, italic=True), {key})
        subtitles.set_cue(self.data, key, .2, .8, '校正后')
        first = next(row for row in self.data['subtitles'] if row['id'] == key)
        self.assertEqual(subtitles.caption_style(self.data, first)['size'], 91)
        self.assertEqual(subtitles.caption_style(self.data, self.second)['size'], 56)
        subtitles.set_style(self.data, dict(size=61))
        self.assertEqual(first['style'], {'italic': True})
        self.assertTrue(subtitles.caption_style(self.data, first)['italic'])
        self.assertEqual(subtitles.caption_style(self.data, first)['size'], 61)
        self.assertEqual(apply_transcript(self.data, self.rows), 1)
        self.assertEqual(first['text'], '校正后')
        self.assertIn(first, self.data['subtitles'])

    def test_default_asr_respects_manual_and_established_styles(self):
        self.data.pop('subtitle_style')
        subtitles.set_cue(self.data, '', .1, .8, '手动')
        self.assertEqual(apply_transcript(self.data, self.rows), 1)
        manual, auto = self.data['subtitles']
        self.assertFalse(subtitles.caption_style(self.data, manual)['bold'])
        self.assertEqual(subtitles.caption_style(self.data, auto)['weight'], 800)
        self.data['subtitle_style'] = dict(bold=True, size=44)
        apply_transcript(self.data, self.rows)
        self.assertEqual(subtitles.caption_style(self.data, self.data['subtitles'][1])['weight'], 700)
        self.assertEqual(subtitles.caption_style(self.data, self.data['subtitles'][1])['size'], 44)

    def test_project_rejects_invalid_scoped_or_shared_style(self):
        for key, value in [('animation', 'other'), ('animation_seconds', 0), ('shadow_color', 'red'),
                           ('weight', 777), ('spacing', float('nan')), ('underline', 'yes'), ('fill_opacity', 111)]:
            for ids in (None, {self.first['id']}):
                with self.subTest(key=key, ids=ids), self.assertRaises(ValueError):
                    data = deepcopy(self.data)
                    subtitles.set_style(data, {key: value}, ids)
                    subtitles.validate_subtitles(data, set(), set())

    def test_per_cue_animation_text_effects_and_overlapping_captions(self):
        def frame(time=.4, **style):
            self.first['style'] = style
            return SubtitleGraphics(self.data, 640, 360).frame_at(time)
        original = frame()
        for change in [dict(underline=True), dict(spacing=10), dict(weight=300), dict(italic=True),
                       dict(color='#ff0000'), dict(stroke=False), dict(background=True), dict(shadow=False),
                       dict(fill=False), dict(position='top')]:
            with self.subTest(change=change):
                self.assertNotEqual(original, frame(**change))
        for effect in ['fade', 'slide', 'pop']:
            self.assertNotEqual(frame(.03, animation=effect), original)
            self.assertEqual(frame(.45, animation=effect), original)
        self.second.update(start=.1, style=dict(position='top', color='#ff0000'))
        overlap = frame()
        self.assertTrue(any(overlap.pixelColor(x,y).red() > 200 for y in range(10, 85) for x in range(245, 395)))
        self.assertTrue(any(overlap.pixelColor(x,y).green() > 200 for y in range(280, 360) for x in range(245, 395)))

    def test_native_style_layout_and_buttons(self):
        theme.apply('dark')
        page = SubtitleStyleControls()
        self.addCleanup(page.close)
        page.setAttribute(Qt.WA_ShowWithoutActivating if args.native else Qt.WA_DontShowOnScreen)
        if args.native:
            page.move(-28000, -28000)
        def update(changes):
            subtitles.set_style(self.data, changes)
            page.load(subtitles.caption_style(self.data))
        page.changed.connect(update)
        page.load(subtitles.caption_style(self.data))
        page.show()
        self.assertEqual(page.presets.currentData(), 'asr')
        page.presets.setCurrentIndex(page.presets.findData('gold'))
        self.assertEqual(self.data['subtitle_style']['color'], '#ffe281')
        page.fields['underline'].click()
        self.assertTrue(self.data['subtitle_style']['underline'])
        page.fields['bold'].click()
        self.assertEqual(self.data['subtitle_style']['weight'], 400)
        page.animation.setCurrentIndex(page.animation.findData('slide'))
        self.assertEqual(self.data['subtitle_style']['animation'], 'slide')
        self.assertTrue(page.fields['animation_seconds'].isEnabled())
        page.presets.setCurrentIndex(page.presets.findData('asr'))
        for width in (272, 396):
            page.resize(width, page.sizeHint().height())
            app.processEvents()
            self.assertEqual(page.width(), width)
            if args.screenshots:
                args.screenshots.mkdir(exist_ok=True, parents=True)
                page.grab().save(str(args.screenshots/f'caption-style-{width}.png'))
            for key, field in page.fields.items():
                self.assertTrue(field.isVisible())
                point = field.mapTo(page, field.rect().bottomRight())
                self.assertTrue(page.rect().contains(point), (key, point, page.rect()))


if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0], *remainder])
