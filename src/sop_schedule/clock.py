from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Protocol


class Clock(Protocol):
    """Minimal clock so tests never wait on wall time."""

    def now(self) -> datetime:
        ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(timezone.utc)


@dataclass
class FrozenClock:
    """Deterministic clock used by the frozen-time acceptance test.

    The value returned by now() is always timezone aware. advance() moves it
    forward without touching the system clock, which keeps the acceptance
    tests instantaneous and repeatable.
    """

    _now: datetime
    movements: list[timedelta] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self._now.tzinfo is None:
            raise ValueError("FrozenClock requires a timezone aware datetime")

    def now(self) -> datetime:
        return self._now

    def advance(self, **kwargs) -> datetime:
        delta = timedelta(**kwargs)
        if delta.total_seconds() < 0:
            raise ValueError("FrozenClock.advance only moves forward")
        self._now = self._now + delta
        self.movements.append(delta)
        return self._now

    def set(self, moment: datetime) -> datetime:
        if moment.tzinfo is None:
            raise ValueError("FrozenClock.set requires a timezone aware datetime")
        self._now = moment
        return self._now
