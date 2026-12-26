"""Shared interaction values; no platform requests or sessions."""
from dataclasses import dataclass


@dataclass(frozen=True)
class ChatReceipt:
    uid: str
    uname: str
    text: str


class InteractionError(ValueError):
    pass


class LoginRequired(InteractionError):
    pass


def __getattr__(name):
    # The legacy domestic bundle also exported Douyu gift records here.
    if name in ('Gift', 'GiftPanel', 'GiftTab', 'Wallet', 'format_yuchi', 'room_number'):
        from . import douyu_gift_models
        return getattr(douyu_gift_models, name)
    raise AttributeError(name)
