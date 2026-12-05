"""AC2: two workers racing the same batch run it exactly once.

The test does not simulate the race with mocks. Two independent sessions are
opened on the same PostgreSQL database, each one standing in for a worker
process, and both are released together on a barrier so the lease statement
is executed while the other session is inside the batch.
"""

from __future__ import annotations

import threading
from datetime import datetime, timezone

import pytest
from sqlalchemy import func, select

from factories import make_member, make_template, membership_config
from sop_schedule import lease as lease_mod
from sop_schedule.models import SchedulerRun, SopInstance, SopTemplate
from sop_schedule.registry import NamedQueryRegistry
from sop_schedule.scheduler import batch_key, run_batch

CRON_INSTANT = datetime(2026, 3, 2, 1, 0, tzinfo=timezone.utc)


def _seed(session_factory, org_id):
    with session_factory() as db:
        for index in range(5):
            make_member(db, org_id, "M-20%d" % index, expires_on=datetime(2026, 3, 10).date())
        template = make_template(
            db,
            org_id,
            membership_config(days=30, window=30),
            next_run_at=CRON_INSTANT,
        )
        db.commit()
        return template.id


def test_two_sessions_racing_the_same_batch_create_the_instances_once(session_factory, org_id, clock):
    template_id = _seed(session_factory, org_id)
    registry = NamedQueryRegistry.default()
    barrier = threading.Barrier(2)
    results: dict[str, object] = {}
    errors: list[BaseException] = []

    def worker(name: str) -> None:
        try:
            with session_factory() as db:
                template = db.get(SopTemplate, template_id)
                barrier.wait(timeout=10)
                results[name] = run_batch(
                    session=db,
                    template=template,
                    scheduled_for=CRON_INSTANT,
                    owner=name,
                    clock=clock,
                    registry=registry,
                )
        except BaseException as exc:  # noqa: BLE001 - surfaced by the assertion below
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(name,)) for name in ("worker-a", "worker-b")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert errors == []
    statuses = sorted(item.status for item in results.values())
    assert statuses == ["created", "lease_busy"], statuses
    assert sum(item.created for item in results.values()) == 5

    with session_factory() as db:
        assert db.execute(select(func.count(SopInstance.id))).scalar_one() == 5
        assert db.execute(select(func.count(SchedulerRun.id))).scalar_one() == 1
        owners = db.execute(select(SchedulerRun.owner)).scalars().all()
        assert len(owners) == 1
        keys = db.execute(select(SopInstance.object_key)).scalars().all()
        assert len(keys) == len(set(keys)) == 5


def test_the_lease_row_is_visible_to_the_second_session_immediately(session_factory, org_id, clock):
    template_id = _seed(session_factory, org_id)
    key = batch_key(template_id, CRON_INSTANT)

    with session_factory() as first, session_factory() as second:
        token = lease_mod.acquire(first, key, "worker-a", clock.now(), 120)
        first.commit()
        assert token is not None
        assert lease_mod.acquire(second, key, "worker-b", clock.now(), 120) is None
        second.commit()

        lease_mod.release(first, token, clock.now())
        first.commit()
        second_token = lease_mod.acquire(second, key, "worker-b", clock.now(), 120)
        assert second_token is not None
        assert second_token.fence == token.fence + 1
        second.commit()


def test_an_expired_lease_can_be_taken_over_and_the_batch_still_runs_once(
    session_factory, org_id, clock
):
    """Worker A dies holding the lease; worker B takes over after expiry."""

    template_id = _seed(session_factory, org_id)
    registry = NamedQueryRegistry.default()
    key = batch_key(template_id, CRON_INSTANT)

    with session_factory() as db:
        template = db.get(SopTemplate, template_id)
        lease_mod.acquire(db, key, "worker-a", clock.now(), 30)
        db.commit()
        clock.advance(seconds=31)
        outcome = run_batch(
            session=db, template=template, scheduled_for=CRON_INSTANT,
            owner="worker-b", clock=clock, registry=registry,
        )
        assert outcome.status == "created"
        assert outcome.recovered is False  # worker A never wrote a run row

    clock.advance(minutes=5)
    with session_factory() as db:
        template = db.get(SopTemplate, template_id)
        again = run_batch(
            session=db, template=template, scheduled_for=CRON_INSTANT,
            owner="worker-b", clock=clock, registry=registry,
        )
        assert again.status == "already_ran"
        assert db.execute(select(func.count(SopInstance.id))).scalar_one() == 5


def test_a_run_row_blocks_a_replay_even_after_the_lease_expires(session_factory, org_id, clock):
    template_id = _seed(session_factory, org_id)
    registry = NamedQueryRegistry.default()
    with session_factory() as db:
        template = db.get(SopTemplate, template_id)
        first = run_batch(
            session=db, template=template, scheduled_for=CRON_INSTANT,
            owner="worker-a", clock=clock, registry=registry,
        )
        assert first.created == 5

    clock.advance(days=1)
    with session_factory() as db:
        template = db.get(SopTemplate, template_id)
        # next_run_at moved on, but a replay of the old instant must still be refused.
        replay = run_batch(
            session=db, template=template, scheduled_for=CRON_INSTANT,
            owner="worker-b", clock=clock, registry=registry,
        )
        assert replay.status == "already_ran"
        assert db.execute(select(func.count(SopInstance.id))).scalar_one() == 5


@pytest.mark.parametrize("attempt", [3])
def test_many_sessions_racing_still_produce_one_batch(session_factory, org_id, clock, attempt):
    template_id = _seed(session_factory, org_id)
    registry = NamedQueryRegistry.default()
    barrier = threading.Barrier(attempt)
    results: list[str] = []
    lock = threading.Lock()

    def worker(name: str) -> None:
        with session_factory() as db:
            template = db.get(SopTemplate, template_id)
            barrier.wait(timeout=10)
            outcome = run_batch(
                session=db, template=template, scheduled_for=CRON_INSTANT,
                owner=name, clock=clock, registry=registry,
            )
            with lock:
                results.append(outcome.status)

    threads = [threading.Thread(target=worker, args=("worker-%d" % i,)) for i in range(attempt)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert results.count("created") == 1
    assert results.count("lease_busy") + results.count("already_ran") == attempt - 1
    with session_factory() as db:
        assert db.execute(select(func.count(SopInstance.id))).scalar_one() == 5
