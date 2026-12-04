"""Check playlist classification without making any media requests."""
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'plugins'))
from tencent_video_live.hls_playlist import parse_playlist


URL = 'https://media.example.test/race/master.m3u8?signature=first'


def media(sequence, segments):
    text = '#EXTM3U\n#EXT-X-TARGETDURATION:6\n'
    if sequence is not None:
        text += f'#EXT-X-MEDIA-SEQUENCE:{sequence}\n'
    return text + ''.join(f'#EXTINF:5.998,\n{segment}\n' for segment in segments)


class PlaylistTests(unittest.TestCase):
    def test_rolling_edge_counts_only_full_segments(self):
        first = media(24, ['a.ts', 'b.ts'])
        refreshed = media(24, ['a.ts?signature=new', 'b.ts?signature=new'])
        advanced = media(25, ['b.ts', 'c.ts'])
        for body, edge in ((first, 26), (refreshed, 26), (advanced, 27),
                           (media(None, ['a.ts']), 1),
                           (first + '#EXT-X-PART:DURATION=0.25,URI="next.m4s"\n', 26)):
            with self.subTest(edge=edge, body=body):
                parsed = parse_playlist(body, URL)
                self.assertEqual((parsed.kind, parsed.end_sequence), ('media', edge))
        # A shrinking window alone cannot prove a new segment exists at its end.
        self.assertEqual(parse_playlist(media(25, ['b.ts']), URL).end_sequence, 26)

    def test_terminal_and_vod_never_prove_a_live_edge(self):
        finite = media(0, ['ad.ts'])
        for marker in ('#EXT-X-ENDLIST', '#EXT-X-PLAYLIST-TYPE:VOD'):
            result = parse_playlist(finite + marker, URL)
            self.assertEqual((result.kind, result.end_sequence), ('ended', None))

    def test_master_resolves_variants_and_preserves_query(self):
        body = ('\ufeff#EXTM3U\r\n#EXT-X-VERSION:3\n'
                '#EXT-X-STREAM-INF:BANDWIDTH=1000000\n../low/list.m3u8?k=2\n'
                '#EXT-X-STREAM-INF:BANDWIDTH=4000000\nhigh.m3u8\n'
                '#EXT-X-STREAM-INF:BANDWIDTH=4000000\nhigh.m3u8\n'
                '#EXT-X-STREAM-INF:BANDWIDTH=4000000\nfile:///local/index.m3u8\n'
                '#EXT-X-STREAM-INF:BANDWIDTH=4000000\nhttps://user:pw@media.example.test/p.m3u8\n')
        parsed = parse_playlist(body, URL)
        self.assertEqual(parsed.kind, 'master')
        self.assertIsNone(parsed.end_sequence)
        self.assertEqual(parsed.variants, ('https://media.example.test/low/list.m3u8?k=2',
                                           'https://media.example.test/race/high.m3u8'))

    def test_partial_invalid_and_mixed_lists_cannot_prove_liveness(self):
        samples = ('service unavailable', '#EXTM3U\n', media(8, []),
                   media(3, ['a.ts']) + '#EXTINF:6,\n',
                   media('bad', ['a.ts']), media(-4, ['a.ts']),
                   media(3, ['a.ts']) + '#EXT-X-SKIP:SKIPPED-SEGMENTS=5',
                   '#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=50\n',
                   media(None, ['a.ts']) + '#EXT-X-STREAM-INF:BANDWIDTH=6\nvariant.m3u8',
                   '#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=50\nfile:///bad\n#EXTINF:6,\nb.ts',
                   '#EXTM3U\n#EXTINF:bad,\na.ts\n', '#EXTM3U\na.ts\n')
        for body in samples:
            with self.subTest(body=body):
                self.assertEqual(parse_playlist(body, URL).kind, 'unknown')


if __name__ == '__main__':
    unittest.main()
