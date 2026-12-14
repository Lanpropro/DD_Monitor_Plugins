"""Account-bound resume points and delivery of confirmed playback positions."""
from __future__ import annotations

from dataclasses import dataclass, replace
import time

from .models import WatchLaterItem, safe_int
from .playback_session import account_key, seconds

KEY = 'watch_progress'
LIMIT = 250


@dataclass
class _Watch:
    account: str
    last_time: float | None = None
    playing: bool = False
    dirty: bool = False
    manual_seek: bool = False
    next_save: float = 0.


class WatchProgress:
    def __init__(self, playback):
        self.playback = playback
        self.reporter = None

    @property
    def context(self):
        return self.playback.owner.context

    def _records(self):
        reader = getattr(self.context, 'setting', None)
        records = reader(KEY, []) if callable(reader) else []
        return [r for r in records if isinstance(r, dict)] if isinstance(records, list) else []

    def _find(self, bvid, account):
        if account:
            return next((r for r in self._records()
                         if r.get('account') == account and r.get('bvid') == bvid), None)

    def begin(self, binding, cookies, *, restore=False, interrupted=False):
        account = account_key(cookies)
        binding.watch = _Watch(account) if account else None
        if restore:
            return  # An explicit wall snapshot includes its own page and position.
        item = binding.item
        record = self._find(binding.bvid, account)
        if interrupted:
            if record:
                quality = safe_int(record.get('quality'))
                binding.quality = quality if 0 < quality <= 1000 else 0
                binding.resume_paused |= record.get('paused') is True
            elif not account or any(r.get('bvid') == binding.bvid for r in self._records()):
                # Resolve the public ID, but do not start viewing on a different login.
                binding.resume_paused = True
        if record:
            if not item.pages and not item.aid:
                item = binding.item = WatchLaterItem.from_api(record) or item
            elif not item.pages and item.parts == 1 and not item.cid and safe_int(record.get('videos')) > 1:
                item = binding.item = replace(item, videos=safe_int(record['videos']))
            part = safe_int(record.get('part'))
            cid = safe_int(record.get('part_cid'))
            if item.pages and cid:
                # Page numbers can change when an uploader inserts or removes a part.
                part = next((i for i, page in enumerate(item.pages) if page.cid == cid), -1)
            if 0 <= part < item.parts:
                if record.get('ended'):
                    return (part + 1) % item.parts, 0.
                position = seconds(record.get('position'))
                duration = item.pages[part].duration if part < len(item.pages) else 0
                return part, 0. if duration and position >= duration else position
        binding.allow_remote_resume = bool(account)
        if item.parts > 1:
            for i, page in enumerate(item.pages):
                if page.cid and page.cid == item.last_cid:
                    return i, 0. if page.duration and item.progress >= page.duration else float(item.progress)
            if not item.pages and 1 <= item.last_page <= item.parts:
                return item.last_page - 1, float(item.progress)
        return 0, self.playback.resume_seconds(item)

    def sample(self, binding, position):
        watch = binding.watch
        if watch is None or binding.state not in ('playing', 'paused'):
            return
        playing = binding.state == 'playing'
        advanced = watch.last_time is not None and position != watch.last_time
        # Opening a paused file, loading a preview or prefetching does not count.
        paused_now = (watch.playing or watch.manual_seek) and not playing
        if playing and not watch.playing:
            watch.next_save = 0.
        if ((advanced and (playing or watch.playing)) or watch.manual_seek or paused_now) and position > 0:
            watch.dirty = True
        watch.manual_seek = False
        watch.last_time, watch.playing = position, playing
        if paused_now or time.monotonic() >= watch.next_save:
            self.flush(binding)

    def flush(self, binding, *, ended=False):
        watch = getattr(binding, 'watch', None)
        if watch is None or not (watch.dirty or ended):
            return
        position = seconds(watch.last_time)
        if not ended and position < 1:
            return
        watch.next_save = time.monotonic() + 15.
        cookies = self.playback.cookie_snapshot()
        if account_key(cookies) != watch.account:
            binding.watch = None
            return
        item = binding.item
        record = dict(account=watch.account, bvid=binding.bvid, aid=item.aid, cid=binding.first_cid,
                      title=item.title[:512], videos=item.parts, duration=item.duration,
                      part=binding.part, part_cid=binding.cid, position=position, ended=ended,
                      paused=binding.state == 'paused', quality=binding.quality)
        records = [r for r in self._records() if (r.get('account'), r.get('bvid'))
                   != (watch.account, binding.bvid)]
        try:
            self.context.set_setting(KEY, [record, *records[:LIMIT - 1]])
        except Exception as error:
            self.playback.owner._log('progress save failed type=' + type(error).__name__)
        else:
            watch.dirty = False
        if self.context.setting('sync_history', True) is True and item.aid > 0 and binding.cid > 0:
            if self.reporter is None:
                from .history_report import HistoryReporter
                self.reporter = HistoryReporter()
            # The sample clock already applies the reporting interval.
            self.reporter.submit(cookies, item.aid, binding.cid, position, force=True, ended=ended)

    def reset_part(self, binding):
        if getattr(binding, 'watch', None):
            self.flush(binding)
            binding.watch = _Watch(binding.watch.account) if binding.watch else None

    def reset(self):
        if self.reporter is not None:
            self.reporter.reset()

    def close(self):
        if self.reporter is not None:
            self.reporter.close()
            self.reporter = None
