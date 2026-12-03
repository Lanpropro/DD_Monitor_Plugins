"""Bounds shared by the capture and its settings."""
TOTAL_BYTES = 1_000_000_000
RESERVE_BYTES = 300_000_000
MEDIA_BYTES = TOTAL_BYTES - RESERVE_BYTES
REPLAY_READ_BYTES = 64_000_000
EVICTION_GRACE_BYTES = 32_000_000
FALLBACK_RATE = 6_000_000
DURATIONS = (60, 180, 300, 600, 900, 1800, 3600)


def normal_duration(value):
    return value if type(value) is int and value in DURATIONS else 0


def estimate(duration, rate):
    rate = rate or FALLBACK_RATE
    capacity_seconds = max(1, MEDIA_BYTES * 8 // rate)
    seconds = min(duration, capacity_seconds) if duration else capacity_seconds
    return seconds, min(MEDIA_BYTES, seconds * rate // 8) if duration else MEDIA_BYTES
