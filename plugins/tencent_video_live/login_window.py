"""Present only the Chromium app window launched for this interactive login."""
import asyncio
import ctypes
from ctypes import wintypes
import subprocess
import sys
from time import monotonic

import aiohttp

from ddm.bili import Cancelled
from . import account_login
from .guest_live import _find_browser
from .room_page import RoomPageError


class LoginWindow:
    def __init__(self, profile):
        if sys.platform != 'win32':
            raise RoomPageError('当前系统不支持内嵌腾讯官网登录页。')
        self.api = ctypes.WinDLL('user32', use_last_error=True)
        self.callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        self.api.EnumWindows.argtypes = (self.callback_type, wintypes.LPARAM)
        self.api.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
        self.api.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
        self.api.GetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int)
        self.api.FindWindowExW.argtypes = (wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR)
        self.api.FindWindowExW.restype = wintypes.HWND
        self.api.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
        self.api.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = 7  # SW_SHOWMINNOACTIVE, until Qt attaches the app window.
        self.hwnd = None
        self.process = subprocess.Popen([
            _find_browser(), '--no-first-run', '--no-default-browser-check', '--disable-background-mode',
            '--disable-sync', '--mute-audio', '--window-position=-32000,-32000',
            f'--user-data-dir={profile}', f'--app={account_login.HOME}',
        ], startupinfo=startup, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _belongs_to_browser(self, hwnd):
        if self.process.poll() is not None:
            return False
        pid = wintypes.DWORD()
        self.api.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value != self.process.pid:
            return False
        name = ctypes.create_unicode_buffer(64)
        self.api.GetClassNameW(hwnd, name, len(name))
        return name.value == 'Chrome_WidgetWin_1'

    def owns(self, hwnd):
        return bool(hwnd and self.hwnd == hwnd and self._belongs_to_browser(hwnd))

    def document_insets(self, hwnd):
        """Physical pixels between the owned app frame and its web content."""
        if not self.owns(hwnd):
            return None
        child = self.api.FindWindowExW(hwnd, None, 'Chrome_RenderWidgetHostHWND', None)
        if not child:
            return None
        frame, doc = wintypes.RECT(), wintypes.RECT()
        if not (self.api.GetWindowRect(hwnd, ctypes.byref(frame))
                and self.api.GetWindowRect(child, ctypes.byref(doc))):
            return None
        if not (frame.left <= doc.left < doc.right <= frame.right + 1
                and frame.top <= doc.top < doc.bottom <= frame.bottom + 1):
            return None  # Chromium is still moving its renderer to match the Qt viewport.
        return (doc.left - frame.left, doc.top - frame.top,
                max(0, frame.right - doc.right), max(0, frame.bottom - doc.bottom))

    def find(self, cancelled, deadline):
        def visit(hwnd, _):
            # The content window is captioned; Chromium also uses hidden message windows.
            if self._belongs_to_browser(hwnd) and self.api.GetWindowLongW(hwnd, -16) & 0x00C00000:
                self.hwnd = hwnd
                return False
            return True
        visit = self.callback_type(visit)
        until = min(deadline, monotonic() + 20)
        while not cancelled.is_set() and self.process.poll() is None and monotonic() < until:
            self.api.EnumWindows(visit, 0)
            if self.hwnd:
                return self.hwnd
            cancelled.wait(.05)
        return None

    def close(self):
        """A normal window close lets Chromium finish writing the dedicated profile."""
        if self.process.poll() is None:
            if self.owns(self.hwnd) and self.api.PostMessageW(self.hwnd, 0x0010, 0, 0):
                try:
                    self.process.wait(timeout=6)
                    return True
                except subprocess.TimeoutExpired:
                    pass
            self.process.terminate()
            self.process.wait(timeout=5)
        return False


def sign_in_embedded(profile, cancelled, publish_window, confirmed, on_status, on_identity=None):
    deadline = monotonic() + 600
    while not cancelled.is_set() and monotonic() < deadline:
        confirmed.clear()
        try:
            window = LoginWindow(profile)
        except (OSError, RoomPageError):
            on_status('native_unavailable')
            raise
        try:
            hwnd = window.find(cancelled, deadline)
            if not hwnd:
                if cancelled.is_set():
                    return False
                on_status('native_unavailable')
                raise RoomPageError('无法嵌入腾讯官网登录页。')
            publish_window(window)
            while not cancelled.is_set() and monotonic() < deadline:
                if window.process.poll() is not None:
                    return False
                if confirmed.wait(.1):
                    break
        finally:
            closed_normally = window.close()
            publish_window(None)
        if cancelled.is_set() or monotonic() >= deadline:
            break

        on_status('verifying')
        verified = None
        if closed_normally:
            try:
                verified = asyncio.run(account_login._verify(profile, cancelled, on_identity))
            except Cancelled:
                if cancelled.is_set():
                    return False
                raise
            except (RoomPageError, OSError, TimeoutError, aiohttp.ClientError):
                pass
        if cancelled.is_set() or monotonic() >= deadline:
            break
        if verified is True:
            return True
        on_status('guest' if verified is False else 'verify_unavailable')
    if cancelled.is_set():
        return False
    on_status('timeout')
    raise RoomPageError('腾讯官网登录等待超时。')
