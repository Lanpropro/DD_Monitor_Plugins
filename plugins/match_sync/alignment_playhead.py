"""Locate a buffered starting position for newly verified long F1 offsets."""
from time import monotonic


def common_start(rows, preferred, reserve):
    """Intersect continuous current-epoch intervals on the reference timeline."""
    available = [(float('-inf'), float('inf'))]
    for history, lag in rows:
        with history.lock:
            bounds = history.bounds()
            if not bounds:
                return None
            intervals = tuple(getattr(history, 'intervals', (bounds,)))
            # A segmented feed delivers bursts. Keep enough future frames for
            # the measured delivery gap as well as the normal playback reserve.
            headroom = reserve + getattr(history, 'arrival_gap', 0.)
        intervals = [(max(lo, bounds[0]) - lag, min(hi, bounds[1]) - headroom - lag)
                     for lo, hi in intervals]
        available = [(max(a, c), min(b, d)) for a, b in available for c, d in intervals
                     if max(a, c) <= min(b, d)]
        if not available:
            return None
    return min((min(hi, max(lo, preferred)) for lo, hi in available), key=lambda t: abs(t - preferred))


def prepare_long_alignment(viewer, key, lag):
    if (not getattr(viewer, 'alignment_search_seconds', None) or abs(lag) <= 15
            or getattr(viewer, 'native_main', None) is not None or viewer.replay.active):
        return True
    joining = viewer.rows[key]
    if joining.user_confirmed:
        return True
    watch = getattr(viewer, 'watch_room', None)
    if watch and watch.link and watch.link.online:
        return True
    main = viewer.alignment.reference
    clock = viewer.live_clock()
    preferred = clock + viewer.shifts()[main]
    sources = [(viewer.rows[main].decoder, 0.), (viewer.rows[key].decoder, lag)]
    previous = viewer.alignment.lags.get(key)
    # Match the existing smooth tracking window used for a buffered correction.
    if (previous is not None and abs(lag - previous) <= .8
            and key not in viewer.rematch_rooms and key not in viewer.rematch_admit and key not in viewer.independent_shifts
            and not joining.needs_epoch_samples):
        # Initial headroom includes a full HLS delivery gap. During playback
        # that headroom is consumed normally before the next segment arrives.
        # An established peer can temporarily run past the latest received
        # frame. Leave it waiting on that clock until the next chunk or epoch.
        for decoder, shift in sources:
            target = preferred + shift
            bounds = decoder.history.bounds_at(target)
            if bounds and bounds[0] <= target <= bounds[1] - .05:
                continue
            latest = decoder.history.bounds() if decoder is joining.decoder else None
            if latest and target >= latest[1] - .05:
                continue
            break
        else:
            return True
    for other in viewer.admitted_rooms - {main, key}:
        row = viewer.rows[other]
        if (row.decoder and row.match_confirmed and not row.paused
                and other in viewer.alignment.lags and other not in viewer.independent_shifts):
            sources.append((row.decoder, viewer.alignment.lags[other]))
    reserve = max(viewer.safety_buffer.target, viewer.reserve_seconds)
    now = monotonic()
    if any(now - decoder.last_frame_received > reserve + getattr(decoder.history, 'arrival_gap', 0.)
           for decoder, _ in sources):
        return False
    start = common_start([(decoder.history, shift) for decoder, shift in sources], preferred, reserve)
    if start is None:
        return False
    viewer.stable_reference_shift = start - clock
    if abs(start - preferred) > .05:
        viewer.rendered_shifts.clear()
        viewer.shift_reference = None
        viewer.locked_clock = None
        viewer.sync_waiting = False
        viewer.audio.flush()
    return True
