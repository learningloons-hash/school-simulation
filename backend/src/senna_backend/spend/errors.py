"""Spend guard exceptions (M5 public contract)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class SpendReason:
    code: str
    message: str


@dataclass(frozen=True)
class SpendGuardRefused(Exception):
    """Preflight gate refusal; maps to HTTP 409."""

    code: str
    reasons: tuple[SpendReason, ...]
    verdict: dict[str, Any]

    def __post_init__(self) -> None:
        if not isinstance(self, Exception):
            return
        Exception.__init__(self, self.code)

    @classmethod
    def from_verdict(cls, verdict: dict[str, Any], reasons: list[SpendReason]) -> SpendGuardRefused:
        return cls(code="spend_guard_refused", reasons=tuple(reasons), verdict=verdict)


class SpendGuardHalt(Exception):
    """Mid-run hard stop; never swallowed or retried."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message