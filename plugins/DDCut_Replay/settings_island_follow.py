"""Move the owned settings island during the native Windows drag."""
import ctypes
from ctypes import wintypes


WM_WINDOWPOSCHANGING = 0x0046
WM_ENTERSIZEMOVE = 0x0231
WM_EXITSIZEMOVE = 0x0232
WM_DPICHANGED = 0x02E0
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
MONITOR_DEFAULTTONEAREST = 2


class WindowPos(ctypes.Structure):
    _fields_ = [('hwnd', wintypes.HWND), ('after', wintypes.HWND),
                ('x', ctypes.c_int), ('y', ctypes.c_int),
                ('cx', ctypes.c_int), ('cy', ctypes.c_int), ('flags', wintypes.UINT)]


class MonitorInfo(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('monitor', wintypes.RECT),
                ('work', wintypes.RECT), ('flags', wintypes.DWORD)]


class NativeIslandFollow:
    def __init__(self):
        self.user = ctypes.WinDLL('user32', use_last_error=True)
        self.user.SetWindowPos.argtypes = (wintypes.HWND, wintypes.HWND, ctypes.c_int,
                                          ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT)
        self.user.MonitorFromRect.argtypes = (ctypes.POINTER(wintypes.RECT), wintypes.DWORD)
        self.user.MonitorFromRect.restype = wintypes.HANDLE
        self.user.GetMonitorInfoW.argtypes = (wintypes.HANDLE, ctypes.POINTER(MonitorInfo))
        self.reset()

    def reset(self):
        self.dragging = self.moved = False
        self.monitor = self.work = None

    def handle(self, owner, address):
        message = wintypes.MSG.from_address(address)
        if message.message == WM_ENTERSIZEMOVE:
            self.reset()
            self.dragging = True
        elif message.message == WM_EXITSIZEMOVE:
            self.reset()
            owner.sync_navigation_island()
        elif message.message == WM_DPICHANGED:
            self.moved = False
        elif message.message == WM_WINDOWPOSCHANGING and self.dragging:
            self.moved = False
            island = owner.navigation_island
            if not message.lParam or not island.isVisible():
                return
            position = WindowPos.from_address(message.lParam)
            if position.flags & SWP_NOMOVE:
                return
            scale = owner.devicePixelRatioF()
            width, height = round(owner.width() * scale), round(owner.height() * scale)
            if not position.flags & SWP_NOSIZE and (position.cx, position.cy) != (width, height):
                return  # Qt will place the island after relayout.
            target = wintypes.RECT(position.x, position.y, position.x + width, position.y + height)
            monitor = self.user.MonitorFromRect(ctypes.byref(target), MONITOR_DEFAULTTONEAREST)
            if monitor != self.monitor:
                info = MonitorInfo()
                info.size = ctypes.sizeof(info)
                self.monitor = monitor
                self.work = info.work if self.user.GetMonitorInfoW(monitor, ctypes.byref(info)) else None
            x = target.left - round(owner.ISLAND_OVERHANG * scale)
            if self.work is not None and self.work.left < target.right and target.left < self.work.right \
                    and self.work.top < target.bottom and target.top < self.work.bottom:
                x = max(x, self.work.left)
            y = target.top + round(owner.island_vertical_offset() * scale)
            # Use the proposed coordinates before Qt receives its move event.
            # A pure position update keeps the island's painted surface and focus.
            self.moved = bool(self.user.SetWindowPos(int(island.winId()), None, x, y, 0, 0,
                                                   SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE))
