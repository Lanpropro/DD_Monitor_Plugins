"""Restore a question mark on a bare Japanese negative with a voiced terminal rise."""
import re

try:
    from .music_detection import pitch_trace
except ImportError:
    from music_detection import pitch_trace


_NEGATIVE_END = re.compile(r'(?:くない|じゃない)[。．.]?$')


def restore_negative_question(text, samples, np, source_language):
    if source_language not in ('日语', 'Japanese') or not _NEGATIVE_END.search(text):
        return text
    # 16 kHz mono, as supplied to ASR. Analyze only the end of a finalized phrase.
    tail = samples[-16000:]
    if len(tail) < 3200:
        return text
    pitch = pitch_trace(tail, np, hop=160)
    frames = np.lib.stride_tricks.sliding_window_view(tail, 800)[::160]
    power = np.mean(frames * frames, axis=1)
    # Ignore quiet periodic background after speech. A discontinuous or octave-jumping
    # contour is insufficient evidence of a question when the stream contains music.
    voiced = np.isfinite(pitch) & (power >= power.max() * .04)
    indices = np.flatnonzero(voiced)
    if not len(indices):
        return text
    end = indices[-1]
    # VAD may include half a second of room tone after the last syllable.
    # Accept that longer tail only when it remains quiet throughout; a new
    # syllable or a loud unvoiced sound can change the terminal contour.
    trailing = len(pitch) - 1 - end
    quiet_limit = .025 if trailing > 40 else .1
    if trailing > 65 or np.any(power[end + 4:] > power.max() * quiet_limit):
        return text
    # Each hop is 10 ms. Look for a sustained glide over the last 160 ms;
    # pitch_trace reports semitones, so comparisons don't depend on voice register.
    indices = indices[indices > end - 16]
    if (len(indices) < 12 or indices[-1] - indices[0] < 13
            or np.max(np.diff(indices)) > 3):
        return text
    contour = pitch[indices]
    steps = np.diff(contour)
    if (np.max(np.abs(steps)) > 3 or np.median(contour[-3:]) - np.median(contour[:4]) < 3
            or np.count_nonzero(steps < -.3) > 2
            or contour[-1] < np.max(contour) - .5):
        return text
    return text.rstrip('。．.') + '？'
