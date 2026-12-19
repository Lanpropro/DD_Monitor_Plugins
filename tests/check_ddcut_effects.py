"""Preview/export timing, colour grading and persistence for DDCut video layers."""
from pathlib import Path
import sys
import tempfile
import unittest

from check_ddcut_ranges_chat import app, ffmpeg, media, remainder, run
from PySide6.QtGui import QColor, QImage
from ddcut_ranges_test import project
from ddcut_ranges_test.project_effects import effect_frame, transition_map
from ddcut_ranges_test.project_media import inspect_file, render_project


class VideoEffectsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root / 'source.mp4'
        self.data = project.new_project(free_tracks=True)
        self.data['media'][str(self.path)] = dict(type='video', duration=4, has_audio=False)
        self.data['render'] = dict(width=320, height=180, fps=20)
        for start in (0, 1):
            project.place_media(self.data, str(self.path), start, length=1)
        self.first, self.second = self.data['layers']

    def test_reopen_split_and_validation(self):
        doc = project.ProjectDocument(self.root/'cut.json', self.data)
        style = dict(effect='sepia', effect_strength=.65, transition='black', transition_duration=.4)
        doc.commit(lambda data: project.update_layer(data, self.first['id'], style))
        restored = project.read_project(doc.path)
        self.assertEqual({k: restored['layers'][0][k] for k in style}, style)
        doc.commit(lambda data: project.split_layer(data, self.first['id'], .3))
        self.assertNotIn('transition', self.first)
        self.assertEqual(self.first['effect'], 'sepia')
        self.assertEqual(doc.data['layers'][-1]['transition'], 'black')
        doc.undo()
        self.assertEqual(doc.data['layers'][0]['transition'], 'black')
        doc.undo()
        self.assertNotIn('effect', doc.data['layers'][0])
        doc.redo()
        for invalid in (dict(effect='unknown'), dict(transition=[]), dict(effect_strength=float('nan')),
                        dict(transition_duration=0), dict(effect_strength=True)):
            with self.assertRaises(ValueError):
                doc.commit(lambda data: data['layers'][0].update(invalid))
            self.assertEqual(doc.data['layers'][0]['effect'], 'sepia')

    def test_same_track_only_and_short_clip(self):
        self.first.update(transition='white', transition_duration=1)
        self.second.update(transition='black', transition_duration=1, duration=.3)
        windows = transition_map(project.placed_layers(self.data))
        self.assertEqual(windows[self.first['id']], [('out', 'white', .5)])
        self.assertAlmostEqual(sum(span for _, _, span in windows[self.second['id']]), .3)
        for track, start in ((2, 1), (1, 1.1)):
            self.second.update(track=track, at=start)
            windows = transition_map(project.placed_layers(self.data))
            self.assertEqual(windows[self.first['id']], [('out', 'white', 1)])
            self.assertEqual(windows[self.second['id']], [('out', 'black', .3)])

    def test_frame_colour_chat_and_decoder_cache(self):
        source = QImage(9, 5, QImage.Format_RGB32)
        source.fill(QColor('#8090a0'))
        original = source.pixelColor(0, 0)
        self.assertIs(effect_frame(source, self.first, 0, {}), source)
        chat = QImage(source.size(), QImage.Format_ARGB32_Premultiplied)
        chat.fill(0)
        chat.setPixelColor(0, 0, QColor('red'))
        self.first.update(effect='mono')
        rendered = effect_frame(source, self.first, 0, {}, chat)
        self.assertEqual(len(set(rendered.pixelColor(0, 0).getRgb()[:3])), 1)
        self.assertNotEqual(rendered.pixelColor(0, 0), rendered.pixelColor(1, 0))
        for kind in ('cool', 'warm'):
            self.first.update(effect=kind)
            colour = effect_frame(source, self.first, .5, {}).pixelColor(0, 0)
            self.assertEqual(colour.red() > original.red(), kind == 'warm')
            self.assertEqual(colour.blue() > original.blue(), kind == 'cool')
        self.first.update(effect_strength=0)
        self.assertIs(effect_frame(source, self.first, 0, {}), source)
        self.assertEqual(source.pixelColor(0, 0), original)

    def test_real_export_matches_frame_colours_across_cut_and_partial_range(self):
        run(ffmpeg, '-y', '-v', 'error', '-f', 'lavfi', '-i', 'color=#C04020:s=320x180:r=20:d=4',
            '-c:v', 'libx264', '-threads', 1, self.path)
        self.data['media'][str(self.path)] = inspect_file(media.Job('probe', 'test'), ffmpeg, self.path, self.root)
        self.first.update(effect='mono', transition='white', transition_duration=.6, speed=2)
        self.second.update(effect='sepia', effect_strength=.5, transition='black', transition_duration=.3)
        source = QImage(4, 4, QImage.Format_RGB32)
        source.fill(QColor('#C04020'))
        fades = transition_map(project.placed_layers(self.data))
        for begin, length in ((0, 2), (.85, .6)):
            target = self.root / f'render-{begin}.mp4'
            render_project(media.Job('effects', 'test'), ffmpeg, self.data, target, self.root,
                           begin=begin, length=length)
            decoded = run(ffmpeg, '-v', 'error', '-i', target, '-vf', 'crop=2:2',
                          '-pix_fmt', 'rgb24', '-f', 'rawvideo', '-').stdout
            self.assertEqual(len(decoded), round(length * 20) * 12)
            for index in range(len(decoded)//12):
                stamp = begin + index/20
                item = self.first if stamp < 1 else self.second
                expected = effect_frame(source, item, stamp - item['at'], fades).pixelColor(0, 0).getRgb()[:3]
                actual = tuple(decoded[index*12:index*12+3])
                self.assertLessEqual(max(abs(a-b) for a, b in zip(actual, expected)), 12,
                                     (begin, stamp, actual, expected))


if __name__ == '__main__':
    result = unittest.main(argv=[sys.argv[0], *remainder], exit=False)
    app.shutdown()
    raise SystemExit(0 if result.result.wasSuccessful() else 1)
