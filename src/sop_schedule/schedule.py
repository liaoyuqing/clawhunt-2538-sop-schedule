"""Schedule specs: cron expressions and daily / weekly / monthly presets.

Every shape is normalised to a single cron expression plus a timezone, so the
scheduler has exactly one code path to evaluate. Evaluation runs against an
injected clock, which is what makes the frozen-time test possible without
sleeping.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .errors import InvalidSchedule

MAX_SEARCH_DAYS = 366
_SEARCH_MINUTES = MAX_SEARCH_DAYS * 24 * 60

_RANGES = {
    "minute": (0, 59),
    "hour": (0, 23),
    "day": (1, 31),
    "month": (1, 12),
    "dow": (0, 6),
}


def _parse_field(text: str, name: str) -> tuple[frozenset[int], bool]:
    """Parse one cron field. Returns (values, is_wildcard)."""

    low, high = _RANGES[name]
    values: set[int] = set()
    raw = text.strip()
    if not raw:
        raise InvalidSchedule("cron field " + name + " is empty")
    star = raw == "*"
    for chunk in raw.split(","):
        chunk = chunk.strip()
        if not chunk:
            raise InvalidSchedule("cron field " + name + " has an empty list item")
        step = 1
        if "/" in chunk:
            base, _, step_text = chunk.partition("/")
            if not step_text.isdigit() or int(step_text) <= 0:
                raise InvalidSchedule("cron field " + name + " has an invalid step")
            step = int(step_text)
        else:
            base = chunk
        if base == "*":
            start, end = low, high
        elif "-" in base:
            left, _, right = base.partition("-")
            if not left.isdigit() or not right.isdigit():
                raise InvalidSchedule("cron field " + name + " has a non numeric range")
            start, end = int(left), int(right)
        else:
            if not base.isdigit():
                raise InvalidSchedule("cron field " + name + " has a non numeric value")
            start = end = int(base)
        if start < low or end > high or start > end:
            raise InvalidSchedule(
                "cron field %s value out of range %d..%d" % (name, low, high),
                {"field": name, "value": chunk},
            )
        values.update(range(start, end + 1, step))
    if not values:  # pragma: no cover - defensive
        raise InvalidSchedule("cron field " + name + " resolved to no value")
    return frozenset(values), star


@dataclass(frozen=True)
class Cron:
    minute: frozenset[int]
    hour: frozenset[int]
    day: frozenset[int]
    month: frozenset[int]
    dow: frozenset[int]
    dom_restricted: bool
    dow_restricted: bool
    expression: str

    @classmethod
    def parse(cls, expression: str) -> "Cron":
        fields = expression.split()
        if len(fields) != 5:
            raise InvalidSchedule(
                "cron expression must have five fields (minute hour day month weekday)",
                {"expression": expression, "fields": len(fields)},
            )
        minute, _minute_star = _parse_field(fields[0], "minute")
        hour, _hour_star = _parse_field(fields[1], "hour")
        day, day_star = _parse_field(fields[2], "day")
        month, _month_star = _parse_field(fields[3], "month")
        dow, dow_star = _parse_field(fields[4], "dow")
        return cls(
            minute=minute,
            hour=hour,
            day=day,
            month=month,
            dow=dow,
            dom_restricted=not day_star,
            dow_restricted=not dow_star,
            expression=" ".join(fields),
        )

    def matches_day(self, moment: datetime) -> bool:
        if moment.month not in self.month:
            return False
        dom_ok = moment.day in self.day
        dow_ok = (moment.isoweekday() % 7) in self.dow
        if self.dom_restricted and self.dow_restricted:
            # POSIX cron: when both day fields are restricted the day matches
            # if either one matches.
            return dom_ok or dow_ok
        if self.dom_restricted:
            return dom_ok
        if self.dow_restricted:
            return dow_ok
        return True

    def matches_minute(self, moment: datetime) -> bool:
        return moment.minute in self.minute and moment.hour in self.hour


def _normalise_hm(value: str) -> tuple[int, int]:
    text = (value or "").strip()
    if len(text) != 5 or text[2] != ":":
        raise InvalidSchedule("time must use HH:MM", {"value": value})
    hour_text, minute_text = text[:2], text[3:]
    if not hour_text.isdigit() or not minute_text.isdigit():
        raise InvalidSchedule("time must use HH:MM", {"value": value})
    hour, minute = int(hour_text), int(minute_text)
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise InvalidSchedule("time is outside 00:00..23:59", {"value": value})
    return hour, minute


def _zone(name: str | None) -> ZoneInfo:
    zone_name = (name or "UTC").strip()
    try:
        return ZoneInfo(zone_name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise InvalidSchedule("unknown timezone", {"timezone": name}) from exc


def expand_preset(schedule: dict) -> str:
    """Turn a preset into the equivalent cron expression."""

    kind = schedule.get("kind")
    hour, minute = _normalise_hm(str(schedule.get("at", "")))
    if kind == "daily":
        return "%d %d * * *" % (minute, hour)
    if kind == "weekly":
        days = schedule.get("weekdays") or []
        if not isinstance(days, list) or not days:
            raise InvalidSchedule("weekly preset needs a non empty weekdays list")
        crons = []
        for item in days:
            if not isinstance(item, int) or isinstance(item, bool) or not 1 <= item <= 7:
                raise InvalidSchedule("weekdays uses ISO numbers 1..7 (Monday..Sunday)", {"value": item})
            crons.append(item % 7)  # ISO 7 (Sunday) maps to cron 0
        unique = sorted(set(crons))
        return "%d %d * * %s" % (minute, hour, ",".join(str(d) for d in unique))
    if kind == "monthly":
        day = schedule.get("day")
        if not isinstance(day, int) or isinstance(day, bool) or not 1 <= day <= 31:
            raise InvalidSchedule("monthly preset needs day in 1..31")
        return "%d %d %d * *" % (minute, hour, day)
    raise InvalidSchedule("unknown schedule kind", {"kind": kind})


@dataclass(frozen=True)
class Schedule:
    cron: Cron
    timezone: ZoneInfo
    source: str

    @classmethod
    def from_config(cls, schedule: dict) -> "Schedule":
        if not isinstance(schedule, dict):
            raise InvalidSchedule("schedule must be an object")
        kind = str(schedule.get("kind") or "").strip().lower()
        zone = _zone(schedule.get("timezone"))
        if kind == "cron":
            expression = str(schedule.get("expression") or "").strip()
            if not expression:
                raise InvalidSchedule("cron schedule needs an expression")
            cron = Cron.parse(expression)
            source = "cron"
        elif kind in ("daily", "weekly", "monthly"):
            cron = Cron.parse(expand_preset(schedule))
            source = kind
        else:
            raise InvalidSchedule(
                "schedule.kind must be one of cron, daily, weekly, monthly", {"kind": kind}
            )
        return cls(cron=cron, timezone=zone, source=source)

    def next_after(self, after: datetime) -> datetime:
        """First matching instant strictly after the given moment (UTC in, UTC out)."""

        if after.tzinfo is None:
            raise ValueError("next_after requires a timezone aware datetime")
        start = after.astimezone(timezone.utc).replace(second=0, microsecond=0) + timedelta(minutes=1)
        cursor = start
        checked_days: dict[tuple[int, int, int], bool] = {}
        for _ in range(_SEARCH_MINUTES):
            local = cursor.astimezone(self.timezone)
            key = (local.year, local.month, local.day)
            day_ok = checked_days.get(key)
            if day_ok is None:
                day_ok = self.cron.matches_day(local)
                checked_days[key] = day_ok
            if not day_ok:
                # No minute of the rest of this local day can match, so jump
                # to the next local midnight instead of scanning minute by minute.
                tomorrow = local.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
                cursor = tomorrow.astimezone(timezone.utc)
                continue
            if self.cron.matches_minute(local):
                return cursor
            cursor = cursor + timedelta(minutes=1)
        raise InvalidSchedule(
            "cron expression never fires within the search horizon",
            {"expression": self.cron.expression, "days": MAX_SEARCH_DAYS},
        )

    def occurrences_between(self, start: datetime, end: datetime) -> list[datetime]:
        found: list[datetime] = []
        cursor = start
        while True:
            nxt = self.next_after(cursor)
            if nxt > end:
                return found
            found.append(nxt)
            cursor = nxt
