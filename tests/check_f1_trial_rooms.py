"""Check saved-room compatibility and selection from the official IPTV clear feeds."""
import argparse
from importlib import import_module
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools/f1_monitor'))
from live_trial import CCTV_FEEDS, selected_rooms


class TrialRoomsTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'config.json'
        self.saved = 'm3u:preset:saved'
        self.followed = 'm3u:followed'
        self.url = 'https://example.invalid/trial.m3u8'
        self.config = {
            'plugins': {
                'f1_play': {'main_room': self.saved,
                            'rooms': [{'room_id': 'douyu:123'}, {'room_id': self.saved}]},
                'm3u_live': {'channels': {self.followed: {'url': self.url}}},
            },
            'rooms': [self.followed, 456, 'douyu:789'],
        }

    def select(self, peer=None):
        self.path.write_text(json.dumps(self.config), encoding='utf-8')
        return selected_rooms(self.path, peer)

    def test_saved_pair_is_default(self):
        self.assertEqual(self.select(), (self.saved, 'douyu:123', {}))

    def test_override_pairs_the_followed_iptv_with_the_requested_followed_room(self):
        settings = {'m3u_live': {'channels': {self.followed: {'name': 'IPTV', 'url': self.url}}}}
        for peer in ('456', 'douyu:789'):
            with self.subTest(peer=peer):
                self.assertEqual(self.select(peer), (self.followed, peer, settings))

    def test_override_rejects_unfollowed_peer_even_if_saved(self):
        with self.assertRaisesRegex(ValueError, 'followed commentary room'):
            self.select('douyu:123')

    def test_override_requires_exactly_one_followed_iptv(self):
        for native_rooms in ([], [self.followed, self.saved]):
            with self.subTest(native_rooms=native_rooms):
                self.config['rooms'] = [*native_rooms, 'douyu:789']
                with self.assertRaisesRegex(ValueError, 'one followed IPTV'):
                    self.select('douyu:789')

    def test_cctv_feeds_preserve_role_order_and_need_no_saved_rooms(self):
        for main, peer in ((1, 28), (28, 1), (15, 19)):
            with self.subTest(main=main, peer=peer):
                selected = selected_rooms(self.path, cctv_feeds=(main, peer))
                self.assertEqual(selected, (f'm3u:preset:cctv-sports-live-{main}',
                                            f'm3u:preset:cctv-sports-live-{peer}', {}))
        self.assertFalse(self.path.exists())

    def test_unsupported_or_duplicate_clear_feed_pair(self):
        for pair in ((1, 1), (2, 16), (17, 1), (18, 2), (29, 3), (4,)):
            with self.subTest(pair=pair), self.assertRaises(ValueError):
                selected_rooms(self.path, cctv_feeds=pair)
        with self.assertRaises(ValueError):
            selected_rooms(self.path, followed_peer='456', cctv_feeds=(1, 2))


def check_archive(path):
    with TemporaryDirectory() as directory, ZipFile(path) as archive:
        source = Path(directory) / 'm3u_live'
        source.mkdir()
        (source / '__init__.py').touch()
        for name in ('playlist.py', 'cctv_sports.py', 'presets.py'):
            (source / name).write_bytes(archive.read(f'm3u_live/{name}'))
        with patch.object(sys, 'path', [directory, *sys.path]):
            feeds = import_module('m3u_live.cctv_sports')
            presets = import_module('m3u_live.presets')
            assert tuple(CCTV_FEEDS) == tuple(feeds.CLEAR_FEEDS)
            for number in CCTV_FEEDS:
                peer = next(other for other in CCTV_FEEDS if other != number)
                key, _, settings = selected_rooms(None, cctv_feeds=(number, peer))
                assert settings == {} and key in feeds.CLEAR_PRESETS and key in presets.PRESETS
                assert feeds.room_id_for_cctv_page(feeds.CLEAR_PAGES[key]) == key
        print(f'PASS: all {len(CCTV_FEEDS)} CCTV room IDs match the official IPTV Play preset and page maps')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument('--iptv-archive', type=Path)
    args, rest = parser.parse_known_args()
    if args.iptv_archive is not None:
        check_archive(args.iptv_archive)
    unittest.main(argv=[sys.argv[0], *rest])
