from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from sop_schedule.errors import InvalidSchedule
from sop_schedule.schedule import Schedule, expand_preset

SHANGHAI = ZoneInfo("Asia/Shanghai")


def utc(*args) -> datetime:
    return datetime(*args, tzinfo=timezone.utc)


def test_cron_next_after_is_strictly_after_the_given_minute():
    schedule = Schedule.from_config(
        {"kind": "cron", "expression": "0 9 * * *", "timezone": "Asia/Shanghai"}
    )
    # 09:00 Shanghai == 01:00 UTC
    assert schedule.next_after(utc(2026, 3, 2, 1, 0)) == utc(2026, 3, 3, 1, 0)
    assert schedule.next_after(utc(2026, 3, 2, 0, 59)) == utc(2026, 3, 2, 1, 0)


def test_weekly_preset_only_fires_on_the_selected_iso_weekdays():
    schedule = Schedule.from_config(
        {"kind": "weekly", "at": "09:30", "weekdays": [1, 4], "timezone": "Asia/Shanghai"}
    )
    assert schedule.cron.expression == "30 9 * * 1,4"
    # 2026-03-02 is a Monday.
    first = schedule.next_after(utc(2026, 3, 2, 0, 0))
    assert first == utc(2026, 3, 2, 1, 30)
    second = schedule.next_after(first)
    assert second == utc(2026, 3, 5, 1, 30)  # Thursday
    third = schedule.next_after(second)
    assert third == utc(2026, 3, 9, 1, 30)  # next Monday


def test_monthly_preset_uses_the_local_calendar_day():
    schedule = Schedule.from_config(
        {"kind": "monthly", "at": "08:00", "day": 15, "timezone": "Asia/Shanghai"}
    )
    assert schedule.cron.expression == "0 8 15 * *"
    assert schedule.next_after(utc(2026, 3, 2)) == utc(2026, 3, 15, 0, 0)


def test_daily_preset_expands_to_the_same_expression_every_time():
    assert expand_preset({"kind": "daily", "at": "07:05"}) == "5 7 * * *"


def test_timezone_shifts_the_firing_instant_not_the_local_hour():
    shanghai = Schedule.from_config(
        {"kind": "cron", "expression": "0 9 * * *", "timezone": "Asia/Shanghai"}
    )
    berlin = Schedule.from_config(
        {"kind": "cron", "expression": "0 9 * * *", "timezone": "Europe/Berlin"}
    )
    moment = utc(2026, 3, 2, 0, 0)
    assert shanghai.next_after(moment) == utc(2026, 3, 2, 1, 0)
    assert berlin.next_after(moment) == utc(2026, 3, 2, 8, 0)


def test_dom_and_dow_both_restricted_matches_either_field():
    schedule = Schedule.from_config(
        {"kind": "cron", "expression": "0 9 1 * 1", "timezone": "UTC"}
    )
    # 2026-03-01 is a Sunday and the 1st: the day-of-month rule matches.
    assert schedule.next_after(utc(2026, 2, 28, 12, 0)) == utc(2026, 3, 1, 9, 0)
    # 2026-03-02 is a Monday: the weekday rule matches even though it is not the 1st.
    assert schedule.next_after(utc(2026, 3, 1, 10, 0)) == utc(2026, 3, 2, 9, 0)


@pytest.mark.parametrize(
    "schedule",
    [
        {"kind": "cron", "expression": "0 9 * *", "timezone": "UTC"},
        {"kind": "cron", "expression": "0 25 * * *", "timezone": "UTC"},
        {"kind": "cron", "expression": "*/0 9 * * *", "timezone": "UTC"},
        {"kind": "cron", "expression": "0 9 * * *", "timezone": "Mars/Olympus"},
        {"kind": "weekly", "at": "09:00", "weekdays": [], "timezone": "UTC"},
        {"kind": "weekly", "at": "09:00", "weekdays": [8], "timezone": "UTC"},
        {"kind": "monthly", "at": "09:00", "day": 0, "timezone": "UTC"},
        {"kind": "hourly", "at": "09:00", "timezone": "UTC"},
    ],
)
def test_invalid_schedule_shapes_are_rejected(schedule):
    with pytest.raises(InvalidSchedule):
        Schedule.from_config(schedule)


def test_occurrences_between_lists_every_matching_minute():
    schedule = Schedule.from_config(
        {"kind": "cron", "expression": "0 * * * *", "timezone": "UTC"}
    )
    found = schedule.occurrences_between(utc(2026, 3, 2, 0, 0), utc(2026, 3, 2, 4, 0))
    assert [item.hour for item in found] == [1, 2, 3, 4]
