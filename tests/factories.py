"""Fixture data builders. All values are invented for the tests."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from sqlalchemy.orm import Session

from sop_schedule.models import ScanObject, SopTemplate


def make_member(
    session: Session,
    org_id: uuid.UUID,
    key: str,
    *,
    expires_on: date | None = None,
    health: int | None = None,
    health_prev: int | None = None,
    owner_role: str | None = None,
    last_maintenance_on: date | None = None,
    active: bool = True,
) -> ScanObject:
    row = ScanObject(
        org_id=org_id,
        object_type="member",
        object_key=key,
        label="Member " + key,
        membership_expires_on=expires_on,
        health_score=health,
        health_score_prev=health_prev,
        owner_role=owner_role,
        last_maintenance_on=last_maintenance_on,
        active=active,
    )
    session.add(row)
    return row


def make_template(
    session: Session,
    org_id: uuid.UUID,
    config: dict,
    *,
    next_run_at: datetime | None = None,
    name: str = "Quarterly renewal follow up",
    status: str = "active",
) -> SopTemplate:
    template = SopTemplate(
        org_id=org_id,
        name=name,
        status=status,
        trigger_type="schedule",
        trigger_config=config,
        next_run_at=next_run_at,
    )
    session.add(template)
    return template


def membership_config(days: int = 30, window: int = 30, expression: str = "0 9 * * *") -> dict:
    return {
        "schedule": {"kind": "cron", "expression": expression, "timezone": "Asia/Shanghai"},
        "scan": {
            "object_type": "member",
            "named_query": "membership_expiring_within",
            "params": {"days": days},
            "dedupe_window_days": window,
        },
    }


UTC = timezone.utc
