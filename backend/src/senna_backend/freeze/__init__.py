"""Freeze-time offline gates (M-anchors fixture hygiene)."""

from senna_backend.freeze.fixture_hygiene import (
    GENERATOR_VISIBLE_SURFACES,
    H4_RUN_WORDS,
    H8_WINDOW_WORDS,
    NEUTRAL_INITIAL_STATE,
    RUNTIME_INJECTS_SYNTHETIC_DEMOGRAPHICS,
    HygieneInputError,
    HygieneReport,
    check_fixture,
)

__all__ = [
    "GENERATOR_VISIBLE_SURFACES",
    "H4_RUN_WORDS",
    "H8_WINDOW_WORDS",
    "NEUTRAL_INITIAL_STATE",
    "RUNTIME_INJECTS_SYNTHETIC_DEMOGRAPHICS",
    "HygieneInputError",
    "HygieneReport",
    "check_fixture",
]