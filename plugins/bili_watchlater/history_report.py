"""Ordered, best-effort Bilibili progress reports for the current login."""
from collections import OrderedDict
from threading import Event, Lock, Thread
from time import monotonic

from .acceptance_trace import record as trace_event
from .bili_api import BiliAPIError, BiliCancelled, BiliWatchLaterAPI
from .models import safe_int

REPORT_ENDPOINT = 'https://api.bilibili.com/x/v2/history/report'
REPORT_INTERVAL = 15
MAX_ENTRIES = 64


def _send(cookies, aid, cid, progress, cancelled):
    """Send once. Suspend further writes on auth, throttling or risk-control failures."""
    api = BiliWatchLaterAPI()
    try:
        result = api._post_json(REPORT_ENDPOINT, cookies=cookies, cancelled=cancelled, data={
            'aid': str(aid), 'cid': str(cid), 'progress': str(progress), 'csrf': cookies['bili_jct'],
        })
        # The shared API parser converts unrecognized strings to the integer 0.
        if str(result.get('code')) != '0':
            trace_event('history_report', reason='format')
    except BiliCancelled:
        pass
    except BiliAPIError as error:
        trace_event('history_report', reason='api', http_status=error.http_status, code=error.code)
        return (error.login_required or error.intercepted or error.rate_limited
                or error.code in (-352, -401, -403) or error.http_status in (401, 403))
    except Exception:
        # Neither transport exceptions nor server-provided text are safe to log.
        trace_event('history_report', reason='transport')
    finally:
        api.close()
        cookies.clear()
    return False


class HistoryReporter:
    """One sender preserves seek and part order, even if an earlier POST is slow."""

    def __init__(self):
        self._lock = Lock()
        self._cancelled = Event()
        self._closed = False
        self._last = OrderedDict()
        self._pending = OrderedDict()
        self._worker = None

    def submit(self, cookies, aid, cid, position, *, force=False, ended=False):
        """Queue real playback seconds; only a confirmed EOF may report completion."""
        aid, cid = safe_int(aid), safe_int(cid)
        progress = -1 if ended else safe_int(position)
        if aid <= 0 or cid <= 0 or (not ended and progress <= 0):
            return False
        if not cookies or not cookies.get('SESSDATA') or not cookies.get('bili_jct'):
            return False
        with self._lock:
            if self._closed or self._cancelled.is_set():
                return False
            now = monotonic()
            last = self._last.get(aid)
            if last and last[0] == cid:
                if progress == last[1]:
                    return False
                if not (force or ended) and now - last[2] < REPORT_INTERVAL:
                    return False
            self._last[aid] = (cid, progress, now)
            self._last.move_to_end(aid)
            if len(self._last) > MAX_ENTRIES:
                self._last.popitem(last=False)

            # Use the newest sample, not the largest timestamp. Rewinding is valid.
            key = (aid, cid)
            snapshot = {k: cookies[k] for k in ('SESSDATA', 'bili_jct')}
            self._pending[key] = (snapshot, progress)
            self._pending.move_to_end(key)
            if len(self._pending) > MAX_ENTRIES:
                self._pending.popitem(last=False)
            if self._worker is None:
                self._worker = Thread(target=self._drain, name='watchlater-history', daemon=True)
                try:
                    self._worker.start()
                except RuntimeError:
                    self._worker = None
                    self._pending.clear()
                    self._last.pop(aid)
                    trace_event('history_report', reason='worker')
                    return False
            return True

    def reset(self):
        """Forget queued writes on account change or when sync is disabled."""
        with self._lock:
            self._cancelled.set()
            self._cancelled = Event()
            self._pending.clear()
            self._last.clear()

    def close(self):
        """Drain accepted reports without blocking Qt teardown on the network."""
        with self._lock:
            self._closed = True
            self._last.clear()

    def _drain(self):
        while True:
            with self._lock:
                if not self._pending:
                    self._worker = None
                    return
                (aid, cid), (cookies, progress) = self._pending.popitem(last=False)
                cancelled = self._cancelled
            if _send(cookies, aid, cid, progress, cancelled):
                with self._lock:
                    if cancelled is self._cancelled:
                        cancelled.set()
                        self._pending.clear()
