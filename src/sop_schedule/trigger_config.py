"""Validation of the trigger_config block.

Accepted shape:

    {
      "schedule": {"kind": "cron", "expression": "0 9 * * 1", "timezone": "Asia/Shanghai"},
      "scan": {
        "object_type": "member",
        "named_query": "membership_expiring_within",
        "params": {"days": 60},
        "dedupe_window_days": 30
      }
    }

Presets replace the expression with the preset fields:

    {"kind": "daily",   "at": "09:00", "timezone": "Asia/Shanghai"}
    {"kind": "weekly",  "at": "09:00", "weekdays": [1, 4], "timezone": "Asia/Shanghai"}
    {"kind": "monthly", "at": "09:00", "day": 1, "timezone": "Asia/Shanghai"}

Anything else, in particular a query body or a SQL fragment, is refused with
a 422 before the template is stored.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .errors import InvalidSchedule
from .registry import NamedQueryRegistry, assert_no_sql
from .schedule import Schedule

ALLOWED_SCHEDULE_KEYS = {
    "kind",
    "expression",
    "at",
    "day",
    "weekdays",
    "timezone",
}
ALLOWED_SCAN_KEYS = {"object_type", "named_query", "params", "dedupe_window_days"}
MAX_DEDUPE_DAYS = 730
MIN_DEDUPE_DAYS = 0


@dataclass(frozen=True)
class ScanSpec:
    object_type: str
    named_query: str
    params: dict[str, Any]
    dedupe_window_days: int


@dataclass(frozen=True)
class TriggerConfig:
    schedule: Schedule
    scan: ScanSpec
    raw: dict[str, Any]


def _reject_unknown_keys(block: dict[str, Any], allowed: set[str], where: str) -> None:
    extra = sorted(set(block) - allowed)
    if extra:
        raise InvalidSchedule(
            "unexpected key in " + where,
            {"where": where, "unexpected": extra, "allowed": sorted(allowed)},
        )


def validate_trigger_config(config: Any, registry: NamedQueryRegistry) -> TriggerConfig:
    if not isinstance(config, dict):
        raise InvalidSchedule("trigger_config must be an object")

    # The whole block is screened for SQL carrying keys and literals first so a
    # smuggled query body is refused with the dedicated code, no matter where
    # inside the object it sits.
    assert_no_sql(config, "trigger_config")

    extra = sorted(set(config) - {"schedule", "scan"})
    if extra:
        raise InvalidSchedule(
            "unexpected key in trigger_config",
            {"unexpected": extra, "allowed": ["schedule", "scan"]},
        )

    schedule_block = config.get("schedule")
    if not isinstance(schedule_block, dict):
        raise InvalidSchedule("trigger_config.schedule must be an object")
    _reject_unknown_keys(schedule_block, ALLOWED_SCHEDULE_KEYS, "schedule")
    schedule = Schedule.from_config(schedule_block)

    scan_block = config.get("scan")
    if not isinstance(scan_block, dict):
        raise InvalidSchedule("trigger_config.scan must be an object")
    _reject_unknown_keys(scan_block, ALLOWED_SCAN_KEYS, "scan")

    record = registry.get(str(scan_block.get("named_query") or "").strip())
    object_type = str(scan_block.get("object_type") or record.object_type).strip()
    if object_type != record.object_type:
        raise InvalidSchedule(
            "object_type does not match the registered named query",
            {"object_type": object_type, "named_query": record.name, "expected": record.object_type},
        )

    raw_params = scan_block.get("params")
    if raw_params is None:
        raw_params = {}
    if not isinstance(raw_params, dict):
        raise InvalidSchedule("scan.params must be an object")
    _record, bound = registry.resolve(record.name, raw_params)

    raw_window = scan_block.get("dedupe_window_days", 0)
    if isinstance(raw_window, bool) or not isinstance(raw_window, int):
        raise InvalidSchedule("dedupe_window_days must be an integer")
    if not MIN_DEDUPE_DAYS <= raw_window <= MAX_DEDUPE_DAYS:
        raise InvalidSchedule(
            "dedupe_window_days outside the supported range",
            {"value": raw_window, "min": MIN_DEDUPE_DAYS, "max": MAX_DEDUPE_DAYS},
        )

    return TriggerConfig(
        schedule=schedule,
        scan=ScanSpec(
            object_type=record.object_type,
            named_query=record.name,
            params=bound,
            dedupe_window_days=raw_window,
        ),
        raw=config,
    )


def first_run_at(config: TriggerConfig, now: datetime) -> datetime:
    """Next firing instant after the given moment (used at creation time)."""

    return config.schedule.next_after(now)


def preset_to_cron(schedule_block: dict[str, Any]) -> str:
    """Expose the preset expansion for the docs and the workbench preview."""

    return Schedule.from_config(schedule_block).cron.expression


def describe(config: TriggerConfig) -> dict[str, Any]:
    cron = config.schedule.cron
    return {
        "cron": cron.expression,
        "timezone": str(config.schedule.timezone),
        "source": config.schedule.source,
        "object_type": config.scan.object_type,
        "named_query": config.scan.named_query,
        "params": config.scan.params,
        "dedupe_window_days": config.scan.dedupe_window_days,
    }
