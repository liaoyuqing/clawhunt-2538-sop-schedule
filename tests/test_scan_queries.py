from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from sqlalchemy import select

from factories import make_member
from sop_schedule.models import ScanObject
from sop_schedule.registry import NamedQueryRegistry, ScanContext
from sop_schedule.trigger_config import validate_trigger_config


def _run_query(session, org_id, name: str, params: dict, reference: date) -> list[str]:
    registry = NamedQueryRegistry.default()
    record, bound = registry.resolve(name, params)
    stmt = record.builder(bound, ScanContext(org_id=org_id, reference_date=reference))
    return sorted(row.object_key for row in session.execute(stmt).scalars())


def test_membership_expiring_within_returns_only_the_window(session, org_id):
    make_member(session, org_id, "M-001", expires_on=date(2026, 3, 20))
    make_member(session, org_id, "M-002", expires_on=date(2026, 4, 30))
    make_member(session, org_id, "M-003", expires_on=date(2026, 3, 1))
    make_member(session, org_id, "M-004", expires_on=None)
    session.commit()

    keys = _run_query(session, org_id, "membership_expiring_within", {"days": 30}, date(2026, 3, 2))
    assert keys == ["M-001"]


def test_membership_horizon_widens_with_the_parameter(session, org_id):
    make_member(session, org_id, "M-001", expires_on=date(2026, 3, 20))
    make_member(session, org_id, "M-002", expires_on=date(2026, 4, 30))
    session.commit()

    keys = _run_query(session, org_id, "membership_expiring_within", {"days": 60}, date(2026, 3, 2))
    assert keys == ["M-001", "M-002"]


def test_health_score_dropped_uses_the_previous_score(session, org_id):
    make_member(session, org_id, "M-010", health=62, health_prev=80)
    make_member(session, org_id, "M-011", health=76, health_prev=80)
    make_member(session, org_id, "M-012", health=90, health_prev=88)
    session.commit()

    keys = _run_query(session, org_id, "health_score_dropped", {"points": 10}, date(2026, 3, 2))
    assert keys == ["M-010"]


def test_monthly_maintenance_respects_role_and_month(session, org_id):
    make_member(session, org_id, "M-020", owner_role="steward", last_maintenance_on=None)
    make_member(session, org_id, "M-021", owner_role="steward", last_maintenance_on=date(2026, 2, 20))
    make_member(session, org_id, "M-022", owner_role="steward", last_maintenance_on=date(2026, 3, 1))
    make_member(session, org_id, "M-023", owner_role="operator", last_maintenance_on=None)
    session.commit()

    keys = _run_query(session, org_id, "monthly_maintenance", {"owner_role": "steward"}, date(2026, 3, 2))
    assert keys == ["M-020", "M-021"]


def test_soft_deleted_and_inactive_objects_never_match(session, org_id):
    make_member(session, org_id, "M-030", expires_on=date(2026, 3, 10))
    make_member(session, org_id, "M-031", expires_on=date(2026, 3, 10), active=False)
    deleted = make_member(session, org_id, "M-032", expires_on=date(2026, 3, 10))
    deleted.deleted_at = datetime(2026, 3, 1, tzinfo=timezone.utc)
    session.commit()

    keys = _run_query(session, org_id, "membership_expiring_within", {"days": 30}, date(2026, 3, 2))
    assert keys == ["M-030"]


def test_rows_from_another_organization_are_never_scanned(session, org_id):
    other = uuid.uuid4()
    make_member(session, org_id, "M-040", expires_on=date(2026, 3, 10))
    make_member(session, other, "M-041", expires_on=date(2026, 3, 10))
    session.commit()

    keys = _run_query(session, org_id, "membership_expiring_within", {"days": 30}, date(2026, 3, 2))
    assert keys == ["M-040"]


def test_the_predicate_comes_from_the_registry_not_from_configuration(session, org_id):
    registry = NamedQueryRegistry.default()
    config = validate_trigger_config(
        {
            "schedule": {"kind": "daily", "at": "09:00", "timezone": "UTC"},
            "scan": {
                "object_type": "member",
                "named_query": "health_score_dropped",
                "params": {"points": 20},
                "dedupe_window_days": 0,
            },
        },
        registry,
    )
    make_member(session, org_id, "M-050", health=50, health_prev=80)
    session.commit()

    record = registry.get(config.scan.named_query)
    stmt = record.builder(
        config.scan.params, ScanContext(org_id=org_id, reference_date=date(2026, 3, 2))
    )
    compiled = str(stmt.compile(compile_kwargs={"literal_binds": False}))
    assert "sop_scan_object" in compiled
    assert "sop_instance" not in compiled
    found = session.execute(select(ScanObject.object_key).where(ScanObject.object_key == "M-050"))
    assert found.scalar_one() == "M-050"
