"""Bounds shared by the capture and its settings."""
import ctypes
import os

TOTAL_BYTES = 1_000_000_000
RESERVE_BYTES = 300_000_000
MEDIA_BYTES = TOTAL_BYTES - RESERVE_BYTES
REPLAY_READ_BYTES = 64_000_000
EVICTION_GRACE_BYTES = 32_000_000
EXPORT_OVERLAP_BYTES = 32_000_000
FALLBACK_RATE = 6_000_000
DURATIONS = (60, 180, 300, 600, 900, 1800, 3600)
MAX_MINUTES = 1440


def normal_duration(value):
    return value if type(value) is int and 0 < value <= MAX_MINUTES * 60 and value % 60 == 0 else 0


def estimate(duration, rate, streams=1):
    rate = rate or FALLBACK_RATE
    if duration:
        seconds, media = duration, (duration * rate + 7) // 8
    else:
        seconds, media = MEDIA_BYTES * 8 // rate, MEDIA_BYTES
    return max(1, seconds // max(1, streams)), media


class _MemoryStatus(ctypes.Structure):
    _fields_ = [
        ('length', ctypes.c_uint32),
        ('load', ctypes.c_uint32),
        ('total_physical', ctypes.c_uint64),
        ('available_physical', ctypes.c_uint64),
        ('total_commit', ctypes.c_uint64),
        ('available_commit', ctypes.c_uint64),
        ('total_virtual', ctypes.c_uint64),
        ('available_virtual', ctypes.c_uint64),
        ('extended_virtual', ctypes.c_uint64),
    ]


def memory_headroom():
    """Return a signed growth allowance, leaving memory for Windows and live playback."""
    if os.name != 'nt':
        return None
    status = _MemoryStatus()
    status.length = ctypes.sizeof(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    available = min(status.available_physical, status.available_commit)
    return available - max(RESERVE_BYTES, status.total_physical // 10)
