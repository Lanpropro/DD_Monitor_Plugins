"""Compatibility exports for the original domestic interaction entry."""
from .interaction_control import PlatformInteraction, Request
from .interaction_input import DanmakuEdit, SendDetailsDialog, style_button
from .interaction_popup import AnchoredPopup, RefreshSpinner, picker_style
from ddm import theme
from PySide6.QtWidgets import QDialog, QSpinBox


class DouyuInteraction(PlatformInteraction):
    def __init__(self, context, platform, *, composer_class=None, control_id="douyu_interaction"):
        if composer_class is None:
            from .douyu_input import DouyuComposer
            composer_class = DouyuComposer
        super().__init__(context, platform, composer_class=composer_class, control_id=control_id)


def __getattr__(name):
    # Independent packages only carry the implementation for their own platform.
    if name == 'DouyuComposer':
        from .douyu_input import DouyuComposer
        return DouyuComposer
    if name == 'HuyaComposer':
        from .huya_composer import HuyaComposer
        return HuyaComposer
    if name == 'DouyinComposer':
        from .douyin_composer import DouyinComposer
        return DouyinComposer
    if name in ('GiftButton', 'GiftCard', 'GiftConfirmDialog', 'GiftPopup'):
        from . import douyu_gifts
        return getattr(douyu_gifts, name)
    raise AttributeError(name)
