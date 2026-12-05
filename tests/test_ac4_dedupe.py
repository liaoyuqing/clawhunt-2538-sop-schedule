"""AC4: inside the dedupe window the same object is not triggered twice."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select

from factories import make_member, make_template, membership_config
from sop_schedule.models import SopInstance
from sop_schedule.scheduler import tick

CRON_INSTANT = datetime(2026, 3, 2, 1, 0, tzinfo=timezone.utc)


def _seed(session, org_id):
    make_member(session, org_id, "M-401", expires_on=date(2026, 3, 10))
    make_member(session, org_id, "M-402", expires_on=date(2026, 3, 20))
    session.commit()


def _count(session) -> int:
    return session.execute(select(func.count(SopInstance.id))).scalar_one()


def test_second_run_inside_the_window_creates_nothing(session, org_id, clock, registry):
    _seed(session, org_id)
    make_template(session, org_id, membership_config(days=30, window=7), next_run_at=CRON_INSTANT)
    session.commit()

    clock.set(CRON_INSTANT)
    tick(session, clock, registry, owner="worker-a")
    assert _count(session) == 2

    clock.advance(days=6)
    first = tick(session, clock, registry, owner="worker-a")
    assert _count(session) == 2
    assert first[0].skipped == 2


def test_a_run_outside_the_window_triggers_again(session, org_id, clock, registry):
    _seed(session, org_id)
    make_template(session, org_id, membership_config(days=30, window=7), next_run_at=CRON_INSTANT)
    session.commit()

    clock.set(CRON_INSTANT)
    tick(session, clock, registry, owner="worker-a")

    clock.advance(days=8)
    outcome = tick(session, clock, registry, owner="worker-a")
    assert outcome[0].status == "created"
    assert outcome[0].created == 2
    assert _count(session) == 4


def test_the_window_is_measured_per_template(session, org_id, clock, registry):
    _seed(session, org_id)
    first = make_template(
        session, org_id, membership_config(days=30, window=30), next_run_at=CRON_INSTANT,
        name="Renewal reminder",
    )
    second = make_template(
        session, org_id, membership_config(days=30, window=30), next_run_at=CRON_INSTANT,
        name="Steward follow up",
    )
    session.commit()
    assert first.id != second.id

    clock.set(CRON_INSTANT)
    tick(session, clock, registry, owner="worker-a")
    # Each template owns its own history, so both create the same two objects.
    assert _count(session) == 4


def test_a_zero_window_means_no_suppression(session, org_id, clock, registry):
    _seed(session, org_id)
    make_template(session, org_id, membership_config(days=30, window=0), next_run_at=CRON_INSTANT)
    session.commit()

    clock.set(CRON_INSTANT)
    tick(session, clock, registry, owner="worker-a")
    clock.advance(days=1)
    tick(session, clock, registry, owner="worker-a")
    assert _count(session) == 4


def test_deleting_a_soft_deleted_instance_does_not_reopen_the_window(session, org_id, clock, registry):
    _seed(session, org_id)
    make_template(session, org_id, membership_config(days=30, window=10), next_run_at=CRON_INSTANT)
    session.commit()

    clock.set(CRON_INSTANT)
    tick(session, clock, registry, owner="worker-a")

    rows = session.execute(select(SopInstance)).scalars().all()
    for row in rows:
        row.deleted_at = clock.now()
    session.commit()

    clock.advance(days=2)
    outcome = tick(session, clock, registry, owner="worker-a")
    assert outcome[0].created == 0
    assert outcome[0].skipped == 2


def test_dedupe_applies_to_objects_that_are_still_eligible(session, org_id, clock, registry):
    """A member that stays in the window must not be re-triggered every day."""

    make_member(session, org_id, "M-410", expires_on=date(2026, 3, 20))
    session.commit()
    make_template(session, org_id, membership_config(days=30, window=14), next_run_at=CRON_INSTANT)
    session.commit()

    clock.set(CRON_INSTANT)
    for _ in range(10):
        tick(session, clock, registry, owner="worker-a")
        clock.advance(days=1)

    assert _count(session) == 1


def test_window_boundary_is_inclusive_on_the_start_side(session, org_id, clock, registry):
    _seed(session, org_id)
    make_template(session, org_id, membership_config(days=30, window=5), next_run_at=CRON_INSTANT)
    session.commit()

    clock.set(CRON_INSTANT)
    tick(session, clock, registry, owner="worker-a")

    clock.advance(days=4, hours=23)
    assert tick(session, clock, registry, owner="worker-a")[0].created == 0

    clock.advance(minutes=61)
    assert tick(session, clock, registry, owner="worker-a")[0].created == 2
