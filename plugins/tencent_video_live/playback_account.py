"""Own the dedicated Tencent browser profile and invalidate stale playback generations."""
from pathlib import Path
import os
import re
import shutil
from tempfile import TemporaryDirectory
from threading import Event, Lock
from uuid import uuid4

from PySide6.QtCore import QObject, Signal

from .account_login import sign_in
from .room_page import RoomPageError


class TencentPlaybackAccount(QObject):
    displayChanged = Signal()

    def __init__(self, directory, close_sessions):
        super().__init__()
        self._display = {}
        self._temporary = TemporaryDirectory(prefix='ddm-tencent-account-') if directory is None else None
        self._root = Path(directory if directory is not None else self._temporary.name)
        self._close_sessions = close_sessions
        self._lock = Lock()
        self._change = Lock()
        self._cancel = None
        self._login_window = None
        self._closed = self._switching = False
        self._epoch = uuid4().hex
        self._active = self._restore()
        self._state = 'saved' if self._active else 'guest'
        self._cleanup_retired()

    def _owned(self, path):
        if (path is None or not re.fullmatch('[0-9a-f]{32}', path.name)
                or path.resolve() != self._root.resolve() / path.name):
            return False
        try:
            return (path / '.ddm-tencent-profile').read_bytes() == path.name.encode('ascii')
        except FileNotFoundError:
            return False

    def _restore(self):
        try:
            record = (self._root / 'active').read_bytes()
        except FileNotFoundError:
            return None
        if not re.fullmatch(b'[0-9a-f]{32}', record):
            return None
        path = self._root / record.decode('ascii')
        return path if self._owned(path) else None

    def status(self):
        with self._lock:
            return self._state

    @property
    def identity_generation(self):
        with self._lock:
            return self._epoch

    def snapshot(self):
        with self._lock:
            if self._closed or self._switching:
                raise RoomPageError('腾讯账号会话正在关闭，请稍后重试。')
            return self._epoch, self._active if self._state != 'expired' else None

    def is_current(self, generation):
        with self._lock:
            return self._epoch == generation and not self._switching and not self._closed

    def display_account(self):
        with self._lock:
            return self._display.copy() if self._state == 'verified' else {}

    def mark_verified(self, generation, authenticated, display=None):
        with self._lock:
            if self._epoch != generation or self._active is None or self._closed or self._switching:
                return
            previous = self._state, self._display
            if authenticated is True:
                self._state = 'verified'
                if display:
                    self._display = display.copy()
            elif authenticated is False and self._state != 'expired':
                self._state = 'expired'
                self._display = {}
                self._epoch = uuid4().hex
            changed = previous != (self._state, self._display)
        if changed:
            self.displayChanged.emit()

    def _queue_removal(self, path):
        if self._owned(path):
            info = path.stat()
            # rmtree can remove the ownership marker before reaching a locked file.
            # Keep the verified directory's filesystem identity outside the deletion.
            path.with_suffix('.retired').write_text(f'{info.st_dev}:{info.st_ino}', encoding='ascii')

    def _cleanup_retired(self):
        try:
            active = (self._root / 'active').read_bytes()
        except FileNotFoundError:
            active = b''
        for record in self._root.glob('*.retired'):
            path = record.with_suffix('')
            if (path == self._active or not re.fullmatch('[0-9a-f]{32}', path.name)
                    or path.name.encode('ascii') == active
                    or path.resolve() != self._root.resolve() / path.name):
                continue
            try:
                if path.exists():
                    saved = record.read_text(encoding='ascii')
                    info = path.stat()
                    if (not path.is_dir() or saved != f'{info.st_dev}:{info.st_ino}'
                            or (not info.st_ino or (path / '.ddm-tencent-profile').exists())
                            and not self._owned(path)):
                        continue
                    shutil.rmtree(path)
                record.unlink(missing_ok=True)
            except (OSError, UnicodeError):
                continue  # Windows may still hold a database; retry on logout or next startup.

    def _replace(self, profile, cancel=None, display=None):
        with self._change:
            with self._lock:
                if self._closed or (cancel is not None and cancel.is_set()):
                    return False
                old = self._active
                self._switching = True
            try:
                self._close_sessions()
                active = self._root / 'active'
                with self._lock:
                    if cancel is not None and cancel.is_set():
                        return False
                    self._queue_removal(old)
                    if profile is None:
                        active.unlink(missing_ok=True)
                    else:
                        pending = self._root / (profile.name + '.pending')
                        try:
                            pending.write_text(profile.name, encoding='ascii')
                            os.replace(pending, active)
                        finally:
                            pending.unlink(missing_ok=True)
                    self._active = profile
                    self._display = dict(display or {})
                    self._state = 'verified' if profile else 'guest'
                    self._epoch = uuid4().hex
                self._cleanup_retired()
                return True
            finally:
                with self._lock:
                    self._switching = False

    def begin_login(self):
        self._begin(sign_in)

    def begin_embedded_login(self, on_window, confirm_event, on_status=None):
        from .login_window import sign_in_embedded

        def publish(window):
            with self._lock:
                self._login_window = window
            if window is not None:
                on_window(window.hwnd)

        def login(profile, cancelled, on_identity):
            return sign_in_embedded(profile, cancelled, publish, confirm_event,
                                    on_status or (lambda _status: None), on_identity)
        self._begin(login)

    def owns_login_window(self, hwnd):
        with self._lock:
            return bool(self._login_window and self._cancel and not self._cancel.is_set()
                        and self._login_window.owns(hwnd))

    def login_window_insets(self, hwnd):
        with self._lock:
            if self._login_window and self._cancel and not self._cancel.is_set():
                return self._login_window.document_insets(hwnd)
            return None

    def _begin(self, login):
        cancel = Event()
        with self._lock:
            if self._closed or self._cancel is not None:
                raise RoomPageError('腾讯登录窗口正在使用。')
            self._cancel = cancel
        profile = self._root / uuid4().hex
        try:
            profile.mkdir(mode=0o700, parents=True)
            (profile / '.ddm-tencent-profile').write_text(profile.name, encoding='ascii')
            display = {}
            if login(profile, cancel, display.update):
                self._replace(profile, cancel, display)
        finally:
            with self._lock:
                retained = self._active == profile
                self._cancel = None
            if not retained:
                with self._change:
                    self._queue_removal(profile)
                    self._cleanup_retired()
            if self._closed and self._temporary is not None:
                self._temporary.cleanup()

    def cancel_login(self):
        with self._lock:
            if self._cancel is not None:
                self._cancel.set()

    def logout(self):
        self.cancel_login()
        self._replace(None)

    def close(self):
        self.cancel_login()
        with self._change:
            with self._lock:
                self._closed = True
                self._epoch = uuid4().hex
            self._close_sessions()
        if self._temporary is not None and self._cancel is None:
            self._temporary.cleanup()
