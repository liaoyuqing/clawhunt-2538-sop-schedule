"""AC3: the dry-run list equals the set of objects the real run creates."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from factories import make_member, make_template, membership_config
from sop_schedule.models import SopInstance
from sop_schedule.scheduler import dry_run, tick

CRON_INSTANT = datetime(2026, 3, 2, 1, 0, tzinfo=timezone.utc)


@pytest.fixture()
def seeded(session, org_id):
    for index, expires in enumerate(
        [date(2026, 3, 5), date(2026, 3, 12), date(2026, 3, 30), date(2026, 8, 1)]
    ):
        make_member(session, org_id, "M-30%d" % index, expires_on=expires)
    session.commit()
    return org_id


def test_dry_run_lists_candidates_and_creates_nothing(session, seeded, clock, registry):
    template = make_template(
        session, seeded, membership_config(days=30, window=30), next_run_at=CRON_INSTANT
    )
    session.commit()

    clock.set(CRON_INSTANT)
    preview = dry_run(session, template, clock, registry)

    assert [item["object_key"] for item in preview["would_create"]] == ["M-300", "M-301", "M-302"]
    assert preview["counts"] == {"would_create": 3, "deduped": 0}
    assert session.execute(select(SopInstance)).scalars().all() == []


def test_the_dry_run_set_equals_the_set_the_real_run_creates(session, seeded, clock, registry):
    template = make_template(
        session, seeded, membership_config(days=30, window=30), next_run_at=CRON_INSTANT
    )
    session.commit()

    clock.set(CRON_INSTANT)
    preview = dry_run(session, template, clock, registry)
    tick(session, clock, registry, owner="worker-a")

    created = set(session.execute(select(SopInstance.object_key)).scalars().all())
    planned = {item["object_key"] for item in preview["would_create"]}
    assert planned == created == {"M-300", "M-301", "M-302"}


def test_the_dry_run_set_equals_a_run_whose_window_already_suppresses_objects(
    session, seeded, clock, registry
):
    """Second cycle: both sides must agree on the deduped subset too."""

    template = make_template(
        session, seeded, membership_config(days=30, window=60), next_run_at=CRON_INSTANT
    )
    session.commit()
    clock.set(CRON_INSTANT)
    tick(session, clock, registry, owner="worker-a")

    clock.advance(days=1)
    template = session.get(type(template), template.id)
    template.next_run_at = datetime(2026, 3, 3, 1, 0, tzinfo=timezone.utc)
    session.commit()

    preview = dry_run(session, template, clock, registry)
    assert preview["counts"]["would_create"] == 0
    assert {item["object_key"] for item in preview["deduped"]} == {"M-300", "M-301", "M-302"}

    tick(session, clock, registry, owner="worker-a")
    rows = session.execute(select(SopInstance)).scalars().all()
    assert len(rows) == 3
    assert {row.object_key for row in rows} == {item["object_key"] for item in preview["deduped"]}


def test_dry_run_matches_a_run_that_sees_a_shifted_window(session, seeded, clock, registry):
    """A member crossing into the window between preview and run is reported, not created."""

    template = make_template(
        session, seeded, membership_config(days=30, window=0), next_run_at=CRON_INSTANT
    )
    session.commit()

    clock.set(CRON_INSTANT)
    preview = dry_run(session, template, clock, registry)
    assert preview["counts"]["would_create"] == 3

    # New eligible object appears before the real run starts.
    make_member(session, seeded, "M-304", expires_on=date(2026, 3, 20))
    session.commit()

    clock.advance(minutes=1)
    tick(session, clock, registry, owner="worker-a")
    created = set(session.execute(select(SopInstance.object_key)).scalars().all())

    assert created - {item["object_key"] for item in preview["would_create"]} == {"M-304"}
    assert created & {item["object_key"] for item in preview["would_create"]} == {
        item["object_key"] for item in preview["would_create"]
    }


def test_dry_run_reports_the_normalised_schedule_and_query(session, seeded, clock, registry):
    config = {
        "schedule": {"kind": "weekly", "at": "09:15", "weekdays": [1, 3], "timezone": "Asia/Shanghai"},
        "scan": {
            "object_type": "member",
            "named_query": "membership_expiring_within",
            "params": {"days": 45},
            "dedupe_window_days": 14,
        },
    }
    template = make_template(session, seeded, config, next_run_at=CRON_INSTANT)
    session.commit()

    clock.set(CRON_INSTANT)
    preview = dry_run(session, template, clock, registry)
    assert preview["cron"] == "15 9 * * 1,3"
    assert preview["timezone"] == "Asia/Shanghai"
    assert preview["named_query"] == "membership_expiring_within"
    assert preview["params"] == {"days": 45}
    assert preview["dedupe_window_days"] == 14
    assert preview["scheduled_for"] == CRON_INSTANT.isoformat()
