"""Watch progress and part changes without external account activity."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from check_bili_watchlater import models, plugin_module, streams
from ddm_plugin_bili_watchlater import workers


def multipart():
    return models.WatchLaterItem.from_api(dict(
        bvid='BV1xx411c7mD', aid=12, cid=101, title='测试', duration=240,
        owner=dict(name='作者'), pages=[
            dict(cid=101, part='第一集', duration=100), dict(cid=202, part=' 第二集 ', duration=140)]))


class PlaybackTests(unittest.TestCase):
    def setUp(self):
        self.values = {}
        self.cookies = dict(SESSDATA='fake', bili_jct='fixture')
        self.plugin = plugin_module.BiliWatchLaterPlugin()
        self.plugin.context = SimpleNamespace(
            credentials=lambda _: SimpleNamespace(values=self.cookies, generation=1),
            setting=self.values.get, set_setting=self.values.__setitem__)
        self.tile = SimpleNamespace(room={}, set_status=Mock())
        self.plugin.host.tiles = lambda: [self.tile]
        self.plugin.host.supports_playback = lambda: True
        self.plugin._resolve_cell_from_tile = lambda _: object()
        self.play = self.plugin.playback
        self.play.ensure_tick_timer = Mock()
        self.item = multipart()
        self.store = self.play.progress_store
        self.store.reporter = Mock()
        self.submit = self.store.reporter.submit
        self.enterContext(patch.object(workers.VodResolveRequest, 'start'))

    def start_video(self, item=None):
        item = item or self.item
        self.play.start_vod_for_tile(self.tile, item)
        return self.play.bindings[item.bvid]

    def active(self):
        binding = self.start_video()
        binding.state = 'playing'
        binding.allow_remote_resume = False
        self.tile.room = dict(room_id=binding.bvid, watchlater_bvid=binding.bvid)
        return binding

    def test_select_page_with_no_change_on_failed_request(self):
        binding = self.active()
        binding.progress = 34.
        self.play.select_part(binding, 1)
        rid = binding.request_id
        request = next(w for w in self.play.vod_requests if w.request_id == rid)
        self.assertEqual((request.page, request.cid), (1, 202))
        self.assertEqual((binding.part, binding.cid), (0, 101))
        with patch.object(self.plugin, '_host_player', return_value=Mock()), \
                patch.object(self.plugin, '_apply_tile_chrome'), patch.object(self.plugin, '_sync_fullscreen_state'), \
                patch.object(self.plugin, '_notify_warning') as warn:
            self.play.on_vod_failed(rid, self.play.account_generation, Exception())
            self.assertIn('分 P', warn.call_args.args[0])
        self.assertEqual((binding.state, binding.part, binding.progress), ('playing', 0, 34.))

    def test_successful_selection_resets_previous_media_only_once(self):
        binding = self.active()
        binding.preview = preview = Mock()
        binding.danmaku = [('old',)]
        binding.duration = 100
        old = binding.request_id
        for index in (0, 2, -1, True):
            self.play.select_part(binding, index)
        self.assertEqual(binding.request_id, old)
        self.play.select_part(binding, 1)
        stream = streams.VodStream('https://example.invalid/2', cid=202, last_play_cid=101, last_play_time=44000)
        with patch.object(self.play, 'inject_playback') as inject:
            self.play.on_vod_completed(old, self.play.account_generation, stream)
            inject.assert_not_called()
            self.play.on_vod_completed(binding.request_id, self.play.account_generation, stream)
            inject.assert_called_once_with(binding, stream, 0.)
        self.assertEqual((binding.part, binding.cid, binding.duration), (1, 202, 140))
        preview.release.assert_called_once()
        self.assertIsNone(binding.danmaku)

    def test_pause_rewind_then_readd_uses_real_part_and_local_time(self):
        binding = self.active()
        self.play._prepare_part(binding, 1)
        self.store.sample(binding, 10.)
        self.store.sample(binding, 14.)
        self.store.sample(binding, 19.)
        binding.state = 'paused'
        self.store.sample(binding, 19.)
        self.submit.assert_called_with(self.cookies, 12, 202, 19., force=True, ended=False)
        self.play._finish_manual_seek(binding, 8., False)
        self.store.sample(binding, 8.1)
        self.assertEqual(self.submit.call_args.args[-1], 8.1)
        self.assertNotIn('fake', str(self.values))
        self.assertNotIn('bili_jct', str(self.values))
        bare = models.WatchLaterItem(bvid=binding.bvid)
        other = plugin_module._VodBinding(bare, object(), self.tile)
        self.assertEqual(self.store.begin(other, dict(SESSDATA='another'), interrupted=True), (0, 0.))
        self.assertEqual(other.item.aid, 0)
        self.store.begin(other, self.cookies, interrupted=True)
        restored = other.item
        self.assertEqual((restored.aid, restored.parts, restored.title), (12, 2, '测试'))
        self.play.bindings.clear()
        new = self.start_video()
        self.assertEqual((new.part, new.cid, new.progress), (1, 202, 8.1))
        self.assertFalse(new.allow_remote_resume)
        self.assertEqual(self.play.vod_context[new.request_id]['start'], 8.1)

    def test_initially_paused_and_account_change_do_not_report(self):
        binding = self.active()
        binding.state = 'paused'
        self.store.sample(binding, 0.)
        self.store.sample(binding, 36.)
        self.store.flush(binding)
        self.submit.assert_not_called()
        binding.state = 'playing'
        self.cookies = dict(SESSDATA='new', bili_jct='new')
        self.store.sample(binding, 38.)
        self.assertIsNone(binding.watch)
        self.assertEqual(self.values, {})
        self.submit.assert_not_called()
        self.play.advance_generation()
        self.store.reporter.reset.assert_called_once()

    def test_pause_at_saved_position_and_continue_update_the_interruption_checkpoint(self):
        binding = self.active()
        binding.quality = 64
        self.store.sample(binding, 10.)
        self.store.sample(binding, 12.)
        binding.state = 'paused'
        self.store.sample(binding, 12.)
        saved = self.values['watch_progress'][0]
        self.assertEqual((saved['paused'], saved['quality'], saved['position']), (True, 64, 12.))
        self.play.bindings.clear()
        new = self.start_video()
        self.assertFalse(new.resume_paused)  # Ordinary re-adding still follows auto-play.
        new.state = 'playing'
        self.store.sample(new, 12.)
        self.store.sample(new, 13.)
        self.assertFalse(self.values['watch_progress'][0]['paused'])
        new.state = 'paused'
        self.store.sample(new, 13.)
        new.state = 'playing'
        self.store.sample(new, 13.2)
        self.assertFalse(self.values['watch_progress'][0]['paused'])

    def test_local_position_saved_when_sync_off_and_on_close(self):
        self.values['sync_history'] = False
        binding = self.active()
        self.store.sample(binding, 4.)
        self.store.sample(binding, 8.)
        self.store.sample(binding, 11.5)
        with patch.object(self.plugin, '_restore_tile_chrome'), patch.object(self.plugin, '_restore_order_pill'):
            self.play.detach_binding(binding)
        self.submit.assert_not_called()
        self.assertEqual(self.values['watch_progress'][0]['position'], 11.5)

    def test_ended_advances_to_next_page_and_last_page_restarts(self):
        binding = self.active()
        self.store.flush(binding, ended=True)
        self.assertTrue(self.submit.call_args.kwargs['ended'])
        self.assertEqual(self.store.begin(binding, self.cookies), (1, 0.))
        binding.part, binding.cid = 1, 202
        self.store.flush(binding, ended=True)
        self.assertEqual(self.store.begin(binding, self.cookies), (0, 0.))

    def test_cloud_resume_without_pages_does_not_confuse_p2_with_p1(self):
        item = models.WatchLaterItem.from_api(dict(aid=12, bvid=self.item.bvid,
            cid=202, page=dict(page=2, cid=202), progress=66, duration=240))
        binding = self.start_video(item)
        self.assertEqual((binding.part, binding.progress), (1, 66.))
        self.assertNotEqual(item.part_cid(0), 202)
        self.assertTrue(next(iter(self.play.vod_requests)).load_metadata)

    def test_resolve_maps_cloud_part_before_handing_off_stream_without_pages(self):
        item = models.WatchLaterItem.from_api(dict(aid=12, bvid=self.item.bvid, videos=2,
            owner=dict(name='作者'), cid=101, duration=240))
        binding = self.start_video(item)
        request = next(iter(self.play.vod_requests))
        stream = streams.VodStream('https://example.invalid/1', cid=101,
                                   last_play_cid=202, last_play_time=41220)
        with patch.object(streams, 'resolve_vod', return_value=stream), \
                patch('ddm_plugin_bili_watchlater.bili_api.video_stat', return_value=SimpleNamespace(item=self.item)), \
                patch.object(self.play, 'inject_playback') as inject:
            request.run()
            inject.assert_not_called()
        retry = self.play.vod_context[binding.request_id]
        self.assertEqual((retry['target_part'], retry['start']), (1, 41.22))

    def test_ignore_cloud_position_past_part_end(self):
        binding = self.start_video()
        stream = streams.VodStream('https://example.invalid/1', cid=101, last_play_cid=101, last_play_time=150000)
        with patch.object(self.play, 'inject_playback') as inject:
            self.play.on_vod_completed(binding.request_id, self.play.account_generation, stream)
            inject.assert_called_once_with(binding, stream, 0.)

    def test_local_write_error_does_not_interrupt_playback_or_teardown(self):
        binding = self.active()
        self.plugin.context.set_setting = Mock(side_effect=OSError('write failed'))
        with patch.object(self.plugin, '_log') as log:
            self.store.sample(binding, 6.)
            self.store.sample(binding, 8.)
            log.assert_called_once()
        self.submit.assert_called_once()
        self.assertEqual(binding.state, 'playing')

    def test_progress_survives_readding_a_bare_bvid(self):
        binding = self.active()
        self.play._prepare_part(binding, 1)
        self.store.sample(binding, 11.)
        self.store.sample(binding, 12.)
        self.play.bindings.clear()
        restored = self.start_video(models.WatchLaterItem(bvid=self.item.bvid))
        self.assertEqual((restored.part, restored.progress, restored.item.aid), (1, 12., 12))

    def test_manual_next_does_not_clear_media_before_resolve(self):
        binding = self.active()
        binding.progress = 7.
        self.play.next_binding(binding)
        self.assertEqual((binding.part, binding.progress), (0, 7.))
        self.assertEqual(self.play.vod_context[binding.request_id]['target_part'], 1)

    def test_cloud_resume_milliseconds_resolve_page_before_play(self):
        binding = self.start_video()
        stream = streams.VodStream('https://example.invalid/1', cid=101, last_play_cid=202, last_play_time=41220)
        with patch.object(self.play, 'inject_playback') as inject:
            self.play.on_vod_completed(binding.request_id, self.play.account_generation, stream)
            inject.assert_not_called()
            stream.cid = 202
            self.play.on_vod_completed(binding.request_id, self.play.account_generation, stream)
            inject.assert_called_once_with(binding, stream, 41.22)
            self.assertEqual(binding.part, 1)

    def test_metadata_keeps_page_order_and_cid(self):
        self.assertEqual(self.item.parts, 2)
        self.assertEqual(self.item.pages[1].title, '第二集')
        self.assertEqual(self.item.pages[1].duration, 140)
        self.assertEqual(self.item.part_cid(1), 202)
        self.assertEqual(self.item.part_cid(0), 101)
        self.assertEqual(self.item.part_cid(2), 0)
        partial = models.WatchLaterItem.from_api(dict(aid=1, videos=3,
            pages=[dict(cid=23), {}, dict(cid=12)]))
        self.assertEqual(partial.part_cid(1), 0)
        self.assertEqual(partial.part_cid(2), 12)

    def test_same_tile_drop_keeps_active_position(self):
        binding = self.active()
        binding.progress = 30
        with patch.object(self.play, 'start_resolution') as resolve:
            self.assertIs(self.start_video(), binding)
            resolve.assert_not_called()
        self.assertEqual(binding.progress, 30)

    def test_invalid_page_must_not_return_first_cid(self):
        with patch.object(streams, '_api_json', return_value={'data':[{'cid': 12}]}):
            with self.assertRaises(streams.VodStreamError):
                streams._resolve_cid(None, self.item.bvid, {}, None, 'dash', page=1)


if __name__ == '__main__':
    unittest.main()
