"""AC1: at the cron instant, instances exist for every eligible object."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from factories import make_member, make_template, membership_config
from sop_schedule.models import SopInstance
from sop_schedule.scheduler import tick

REFERENCE = datetime(2026, 3, 2, 0, 55, tzinfo=timezone.utc)  # 08:55 Shanghai
CRON_INSTANT = datetime(2026, 3, 2, 1, 0, tzinfo=timezone.utc)  # 09:00 Shanghai


@pytest.fixture()
def seeded(session, org_id):
    make_member(session, org_id, "M-101", expires_on=date(2026, 3, 12))
    make_member(session, org_id, "M-102", expires_on=date(2026, 3, 28))
    make_member(session, org_id, "M-103", expires_on=date(2026, 6, 1))
    session.commit()
    return org_id


def _instance_keys(session) -> list[str]:
    return sorted(session.execute(select(SopInstance.object_key)).scalars().all())


def test_nothing_runs_before_the_cron_instant(session, seeded, clock, registry):
    make_template(session, seeded, membership_config(days=30, window=30), next_run_at=CRON_INSTANT)
    session.commit()

    clock.set(REFERENCE)
    assert tick(session, clock, registry, owner="worker-a") == []
    assert _instance_keys(session) == []


def test_at_the_cron_instant_every_eligible_object_gets_exactly_one_instance(
    session, seeded, clock, registry
):
    template = make_template(
        session, seeded, membership_config(days=30, window=30), next_run_at=CRON_INSTANT
    )
    session.commit()

    clock.set(CRON_INSTANT)
    outcomes = tick(session, clock, registry, owner="worker-a")

    assert [item.status for item in outcomes] == ["created"]
    assert outcomes[0].created == 2
    assert _instance_keys(session) == ["M-101", "M-102"]

    rows = session.execute(select(SopInstance).order_by(SopInstance.object_key)).scalars().all()
    assert {row.triggered_at for row in rows} == {CRON_INSTANT}
    assert {row.scheduled_for for row in rows} == {CRON_INSTANT}
    assert {row.trigger_source for row in rows} == {"schedule"}
    assert {row.named_query for row in rows} == {"membership_expiring_within"}

    session.refresh(template)
    assert template.next_run_at == CRON_INSTANT + timedelta(days=1)


def test_a_second_tick_at_the_same_instant_is_a_no_op(session, seeded, clock, registry):
    make_template(session, seeded, membership_config(days=30, window=30), next_run_at=CRON_INSTANT)
    session.commit()

    clock.set(CRON_INSTANT)
    first = tick(session, clock, registry, owner="worker-a")
    second = tick(session, clock, registry, owner="worker-a")

    assert len(first) == 1 and first[0].created == 2
    assert second == []
    assert session.execute(select(func.count(SopInstance.id))).scalar_one() == 2


def test_the_next_day_adds_no_duplicate_inside_the_dedupe_window(session, seeded, clock, registry):
    make_template(session, seeded, membership_config(days=30, window=30), next_run_at=CRON_INSTANT)
    session.commit()

    clock.set(CRON_INSTANT)
    tick(session, clock, registry, owner="worker-a")

    clock.advance(days=1)
    outcomes = tick(session, clock, registry, owner="worker-a")

    assert outcomes[0].status == "created"
    assert outcomes[0].created == 0
    assert outcomes[0].skipped == 2
    assert session.execute(select(func.count(SopInstance.id))).scalar_one() == 2


def test_a_paused_template_is_not_due(session, seeded, clock, registry):
    template = make_template(
        session, seeded, membership_config(days=30, window=30), next_run_at=CRON_INSTANT
    )
    template.status = "paused"
    session.commit()

    clock.set(CRON_INSTANT)
    assert tick(session, clock, registry, owner="worker-a") == []
    assert _instance_keys(session) == []
