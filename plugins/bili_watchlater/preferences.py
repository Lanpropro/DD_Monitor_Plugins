"""Plugin-only preferences, persisted through the public host context."""
from .models import HQ_DEFAULT_QN, QUALITY_LABELS

DEFAULTS = dict(default_view='grid', grid_columns=0, card_size='standard', autoplay=False,
                remember_state=True, auto_play=True, default_quality=HQ_DEFAULT_QN, prefetch_next=False,
                video_preview=True, resume_session=False, show_watch_order=True,
                order_include_finished=True, undo_expand_rows=4, hold_speed=3.0, sync_history=True)
HOLD_SPEEDS = (1.25, 1.5, 1.75, 2.0, 2.5, 3.0, 4.0)
CARD_WIDTHS = dict(compact=240, standard=300, large=360)


def read_preferences(context):
    reader = getattr(context, 'setting', None)
    values = {key: reader(key, default) if callable(reader) else default
              for key, default in DEFAULTS.items()}
    if values['default_view'] not in ('grid', 'list'):
        values['default_view'] = 'grid'
    if type(values['grid_columns']) is not int or values['grid_columns'] not in (0, 2, 3, 4, 5, 6):
        values['grid_columns'] = 0
    if not isinstance(values['card_size'], str) or values['card_size'] not in CARD_WIDTHS:
        values['card_size'] = 'standard'
    if type(values['undo_expand_rows']) is not int or not 1 <= values['undo_expand_rows'] <= 10:
        values['undo_expand_rows'] = 4
    if values['hold_speed'] not in HOLD_SPEEDS:
        values['hold_speed'] = DEFAULTS['hold_speed']
    if type(values['default_quality']) is not int or values['default_quality'] not in QUALITY_LABELS:
        values['default_quality'] = HQ_DEFAULT_QN
    for key in ('autoplay', 'remember_state', 'auto_play', 'prefetch_next', 'video_preview', 'resume_session', 'show_watch_order', 'order_include_finished', 'sync_history'):
        values[key] = values[key] is True
    values['prefetch_next'] = values['prefetch_next'] and values['autoplay']
    return values


def save_preferences(context, values):
    for key in DEFAULTS:
        if context.setting(key, DEFAULTS[key]) != values[key]:
            context.set_setting(key, values[key])
