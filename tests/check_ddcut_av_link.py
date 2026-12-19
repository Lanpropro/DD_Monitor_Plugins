"""Run with Python alone. All project saves are confined to a temporary directory."""
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'plugins'))
from DDCut_Replay import project


class LinkedEdits(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.source = str(root / 'source.mp4')
        data = project.new_project(free_tracks=True)
        data['media'][self.source] = dict(type='video', duration=120, has_audio=True)
        self.video = project.place_media(data, self.source, 0, source_in=10, length=6, speed=2)
        self.audio = data['layers'][1]['id']
        self.doc = project.ProjectDocument(root / 'av.ddcut.json', data)

    @property
    def data(self):
        return self.doc.data

    def row(self, item_id):
        return next(row for row in self.data['layers'] if row['id'] == item_id)

    def test_project_unlink_persists_for_new_imports_and_pairing_skips_manual_offsets(self):
        from DDCut_Replay.project_linked import set_project_linking
        self.doc.commit(lambda data: set_project_linking(data, False))
        self.assertIsNone(project.linked_partner(self.data, self.video))
        self.doc.commit(lambda data: project.update_layer(data, self.audio, {'at': 1}))
        new_id = self.doc.commit(lambda data: project.place_media(data, self.source, 10, length=4))
        loaded = project.read_project(self.doc.path)
        self.assertIsNone(project.linked_partner(loaded, new_id))
        set_project_linking(loaded, True)
        self.assertIsNotNone(project.linked_partner(loaded, new_id))
        self.assertIsNone(project.linked_partner(loaded, self.video))

    def test_split_from_audio_and_trim_move_video_in_one_history_entry(self):
        self.row(self.audio).update(volume=.6, fade_out=4)
        right = self.doc.commit(lambda d: project.split_layer(d, self.audio, 2))
        second = project.linked_partner(self.data, right)
        self.assertEqual(second['kind'], 'video')
        self.assertEqual((second['at'], second['in'], second['duration']), (2, 14, 4))
        self.assertEqual(self.row(self.audio)['fade_out'], 2)
        self.assertEqual(project.linked_partner(self.data, self.video)['id'], self.audio)
        self.doc.commit(lambda d: project.update_layer(d, second['id'],
            {'in': 16, 'at': 7, 'duration': 3, 'speed': 1, 'track': 2, 'opacity': .4}))
        voice = self.row(right)
        self.assertEqual((voice['in'], voice['at'], voice['duration'], voice['speed']), (16, 7, 3, 1))
        self.assertEqual((voice['track'], voice['opacity'], voice['volume'], voice['fade_out']), (1, 1, .6, 3))
        self.assertEqual(len(self.doc.undo_stack), 2)
        self.doc.undo()
        self.assertEqual(self.row(right)['at'], 2)
        self.doc.undo()
        self.assertEqual(len(self.data['layers']), 2)
        self.doc.redo()
        self.assertEqual(project.linked_partner(self.data, right)['id'], second['id'])

    def test_detach_persist_relink_and_keep_manual_audio_independent(self):
        self.doc.commit(lambda d: project.set_linked(d, self.video, False))
        self.doc = project.ProjectDocument(self.doc.path)
        self.assertIsNone(project.linked_partner(self.data, self.audio))
        self.assertTrue(project.can_link(self.data, self.audio))
        self.doc.commit(lambda d: project.update_layer(d, self.audio, {'at': 1}))
        self.assertEqual(self.row(self.video)['at'], 0)
        self.assertFalse(project.can_link(self.data, self.audio))
        self.doc.undo()
        self.doc.commit(lambda d: project.set_linked(d, self.audio, True))
        self.assertEqual(project.linked_partner(self.data, self.video)['id'], self.audio)
        independent = project.add_layer(self.data, 'audio', 0, self.source)
        self.row(independent).update(duration=6, speed=2, **{'in': 10})
        self.doc.commit(lambda d: project.remove_items(d, {self.video}))
        self.assertEqual([r['id'] for r in self.data['layers']], [independent])

    def test_migrates_only_unique_exact_pairs(self):
        legacy = deepcopy(self.data)
        for item in legacy['layers']:
            item.pop('av_link', None)
        for mismatch in [{'in': 1}, {'duration': 3}, {'speed': 1}, {'at': 2}, None]:
            data = deepcopy(legacy)
            if mismatch:
                data['layers'][1].update(mismatch)
            else:
                data['layers'].append(dict(data['layers'][1], id='other', track=2))
            project.use_free_tracks(data)
            self.assertIsNone(project.linked_partner(data, self.video))
        project.use_free_tracks(legacy)
        self.assertEqual(project.linked_partner(legacy, self.video)['id'], self.audio)

    def test_duplicate_and_close_only_affected_tracks(self):
        second = self.doc.commit(lambda d: project.duplicate_item(d, self.video))
        self.assertEqual(project.linked_partner(self.data, second)['at'], 6)
        third = project.place_media(self.data, self.source, 16, source_in=30, length=4)
        music = project.add_layer(self.data, 'audio', 20, self.source)
        self.doc.commit(lambda d: project.remove_items(d, {self.video, self.audio, second}, close_gap=True))
        self.assertEqual(self.row(third)['at'], 4)
        self.assertEqual(project.linked_partner(self.data, third)['at'], 4)
        self.assertEqual(self.row(music)['at'], 20)
        self.doc.undo()
        self.assertEqual(self.row(third)['at'], 16)
        self.doc.commit(lambda d: project.remove_items(d, {self.audio}))
        self.assertEqual(self.row(second)['at'], 6)

    def test_v1_conversion_preserves_pair_and_clip_id(self):
        data = project.new_project()
        data['media'] = self.data['media']
        old = project.append_clip(data, self.source, 1, 4)
        project.use_free_tracks(data)
        voice = project.linked_partner(data, old)
        self.assertEqual(voice['kind'], 'audio')
        self.assertEqual(project.linked_partner(data, voice['id'])['id'], old)
        project.update_layer(data, voice['id'], {'at': 3})
        self.assertEqual(data['layers'][0]['at'], 3)

    def test_lock_on_audio_protects_timing_but_allows_video_properties(self):
        self.data['track_states'] = {'audio:1': {'locked': True}}
        self.doc.commit(lambda d: project.update_layer(d, self.video, {'opacity': .7}))
        before = deepcopy(self.data)
        for action in (lambda d: project.update_layer(d, self.video, {'at': 5}),
                       lambda d: project.split_layer(d, self.video, 2),
                       lambda d: project.remove_items(d, {self.video}, close_gap=True)):
            with self.assertRaisesRegex(ValueError, '锁定'):
                self.doc.commit(action)
            self.assertEqual(self.data, before)
            self.assertEqual(len(self.doc.undo_stack), 1)

    def test_conflicting_partner_move_and_asymmetric_ripple_are_atomic(self):
        extra = project.add_layer(self.data, 'audio', 9, self.source)
        self.row(extra)['track'] = 1
        before = deepcopy(self.data)
        with self.assertRaises(ValueError):
            self.doc.commit(lambda d: project.update_layer(d, self.video, {'at': 5}))
        self.assertEqual(self.data, before)
        project.place_media(self.data, self.source, 12, source_in=20, length=4)
        with self.assertRaises(ValueError):
            self.doc.commit(lambda d: project.remove_items(d, {extra}, close_gap=True))
        self.assertEqual(len(self.doc.undo_stack), 0)


if __name__ == '__main__':
    unittest.main()
