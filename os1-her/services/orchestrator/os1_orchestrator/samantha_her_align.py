"""Backward-compatible shim: alias to mave_align."""

from .mave_align import (
    HER_DIALOGUES,
    MAVE_DIALOGUES,
    ChatMlSample,
    MaveAlignment,
    SamanthaAlignment,
)

__all__ = [
    "ChatMlSample",
    "HER_DIALOGUES",
    "MAVE_DIALOGUES",
    "MaveAlignment",
    "SamanthaAlignment",
]
