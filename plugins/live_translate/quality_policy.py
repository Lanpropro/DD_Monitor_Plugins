"""Suspicion signals only; a heuristic is never grounds to delete spoken text."""
import re


_EXCESS = re.compile(r'([ぁ-ゖァ-ヺ一-鿿々ー]+?)(?:すぎる|過ぎる)[。．.]?')


def normalised(text):
    return re.sub(r'[\W_]+', '', text).casefold()


def repetitive(text):
    return bool(re.search(r'(.{3,40}?)\1{2,}', normalised(text)))


def unrelated_korean_expansion(text, previous, seconds):
    """Hold a draft only when an established phrase vanishes in a burst of new syllables."""
    before = re.sub('[^가-힣]', '', previous)
    after = re.sub('[^가-힣]', '', text)
    if len(before) < 6 or len(after) <= max(10 * seconds, 2 * len(before)):
        return False
    return not any(before[i:i + 3] in after for i in range(len(before) - 2))


def recognition_issues(text, seconds, previous=(), language=''):
    value = normalised(text)
    if not value:
        return ['empty_recognition']
    reasons = []
    if seconds >= 3 and len(value) <= 3:
        reasons.append('long_audio_short_text')
    if repetitive(text):
        reasons.append('repeated_recognition')
    if len(value) >= 8 and len(previous) >= 2 and all(normalised(item) == value for item in previous[-2:]):
        reasons.append('repeated_segment')
    if language in ('日语', 'Japanese'):
        form = _EXCESS.fullmatch(text)
        if form and form[1].endswith('しい'):
            reasons.append('irregular_japanese_inflection')
    return reasons


def improves_recognition(candidate, reasons, seconds, previous, language):
    if not candidate:
        return False
    issues = recognition_issues(candidate, seconds, previous, language)
    if 'irregular_japanese_inflection' in reasons:
        # The second listen must still hear a complete "too ..." expression.
        return not issues and _EXCESS.fullmatch(candidate) is not None
    return len(issues) < len(reasons)
