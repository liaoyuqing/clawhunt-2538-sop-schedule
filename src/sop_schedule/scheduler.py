"""One scheduling tick.

Structure of a batch:

1. take the database lease for (template, due instant);
2. declare the run row, unique per (template, due instant);
3. scan, apply the dedupe window, create the instances;
4. release the lease and move next_run_at forward.

The lease and the run row are two independent guards. The lease stops two
workers from doing the same work at the same time; the run row stops a second
attempt from redoing work that already finished, even if its lease expired
because the first process died. Each step commits on its own, so the lease is
visible to the other worker the moment it is taken.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import lease as lease_mod
from .clock import Clock
from .models import SchedulerRun, SopInstance, SopTemplate
from .registry import NamedQueryRegistry
from .scanner import ScanResult, scan_objects
from .trigger_config import TriggerConfig, validate_trigger_config


@dataclass
class BatchOutcome:
    template_id: uuid.UUID
    scheduled_for: datetime
    status: str  # created | lease_busy | already_ran | invalid_config
    created: int = 0
    skipped: int = 0
    object_keys: list[str] = field(default_factory=list)
    detail: str | None = None
    recovered: bool = False


def batch_key(template_id: uuid.UUID, scheduled_for: datetime) -> str:
    return "sop:" + str(template_id) + ":" + scheduled_for.astimezone(timezone.utc).isoformat()


def due_templates(session: Session, now: datetime, limit: int = 100) -> list[SopTemplate]:
    stmt = (
        select(SopTemplate)
        .where(
            SopTemplate.status == "active",
            SopTemplate.trigger_type == "schedule",
            SopTemplate.deleted_at.is_(None),
            SopTemplate.next_run_at.is_not(None),
            SopTemplate.next_run_at <= now,
        )
        .order_by(SopTemplate.next_run_at)
        .limit(limit)
    )
    return list(session.execute(stmt).scalars().all())


def create_instances(
    session: Session,
    template: SopTemplate,
    result: ScanResult,
    now: datetime,
    scheduled_for: datetime,
) -> list[SopInstance]:
    created: list[SopInstance] = []
    for hit in result.eligible:
        instance = SopInstance(
            org_id=template.org_id,
            site_id=template.site_id,
            created_by=template.created_by,
            template_id=template.id,
            object_type=result.object_type,
            object_key=hit.object_key,
            object_label=hit.label,
            scheduled_for=scheduled_for,
            triggered_at=now,
            status="pending",
            trigger_source="schedule",
            named_query=result.named_query,
        )
        session.add(instance)
        created.append(instance)
    return created


def _claim_run(
    session: Session,
    template: SopTemplate,
    scheduled_for: datetime,
    owner: str,
    now: datetime,
) -> tuple[SchedulerRun | None, bool]:
    """Return (run row, recovered). None means the batch already finished."""

    existing = session.execute(
        select(SchedulerRun).where(
            SchedulerRun.template_id == template.id,
            SchedulerRun.scheduled_for == scheduled_for,
        )
    ).scalar_one_or_none()
    if existing is None:
        run = SchedulerRun(
            template_id=template.id,
            scheduled_for=scheduled_for,
            owner=owner,
            started_at=now,
            status="running",
        )
        session.add(run)
        try:
            session.commit()
            return run, False
        except IntegrityError:
            session.rollback()
            existing = session.execute(
                select(SchedulerRun).where(
                    SchedulerRun.template_id == template.id,
                    SchedulerRun.scheduled_for == scheduled_for,
                )
            ).scalar_one_or_none()
            if existing is None:  # pragma: no cover - defensive
                return None, False
    if existing.status == "done":
        return None, False
    # A previous owner died mid batch; its lease has expired (otherwise this
    # worker would never have got here) so the batch is taken over. The dedupe
    # window keeps the takeover from duplicating instances.
    existing.owner = owner
    existing.started_at = now
    existing.status = "running"
    session.commit()
    return existing, True


def run_batch(
    session: Session,
    template: SopTemplate,
    scheduled_for: datetime,
    owner: str,
    clock: Clock,
    registry: NamedQueryRegistry,
    lease_ttl_seconds: int = 120,
    advance_schedule: bool = True,
) -> BatchOutcome:
    """Run one (template, scheduled instant) batch."""

    now = clock.now()
    key = batch_key(template.id, scheduled_for)

    token = lease_mod.acquire(session, key, owner, now, lease_ttl_seconds)
    session.commit()
    if token is None:
        return BatchOutcome(template.id, scheduled_for, "lease_busy")

    run, recovered = _claim_run(session, template, scheduled_for, owner, now)
    if run is None:
        lease_mod.release(session, token, now)
        session.commit()
        return BatchOutcome(template.id, scheduled_for, "already_ran")

    try:
        config: TriggerConfig = validate_trigger_config(template.trigger_config, registry)
    except Exception as exc:  # configuration drifted after the template was saved
        run.status = "invalid_config"
        run.finished_at = now
        session.commit()
        lease_mod.release(session, token, now)
        session.commit()
        return BatchOutcome(template.id, scheduled_for, "invalid_config", detail=str(exc))

    result = scan_objects(
        session=session,
        org_id=template.org_id,
        template_id=template.id,
        spec=config.scan,
        registry=registry,
        reference_date=now.date(),
        now=now,
    )
    created = create_instances(session, template, result, now, scheduled_for)

    run.created_count = (run.created_count or 0) + len(created)
    run.skipped_count = len(result.skipped)
    run.finished_at = now
    run.status = "done"

    if advance_schedule:
        template.next_run_at = config.schedule.next_after(max(now, scheduled_for))
        template.updated_at = now

    session.commit()
    lease_mod.release(session, token, now)
    session.commit()

    return BatchOutcome(
        template_id=template.id,
        scheduled_for=scheduled_for,
        status="created",
        created=len(created),
        skipped=len(result.skipped),
        object_keys=[instance.object_key for instance in created],
        recovered=recovered,
    )


def tick(
    session: Session,
    clock: Clock,
    registry: NamedQueryRegistry,
    owner: str,
    lease_ttl_seconds: int = 120,
    limit: int = 100,
) -> list[BatchOutcome]:
    """One scheduler pass: run every due template at the clock's instant."""

    now = clock.now()
    outcomes: list[BatchOutcome] = []
    for template in due_templates(session, now, limit):
        scheduled_for = template.next_run_at
        if scheduled_for is None:  # pragma: no cover - filtered in the query
            continue
        outcomes.append(
            run_batch(
                session=session,
                template=template,
                scheduled_for=scheduled_for,
                owner=owner,
                clock=clock,
                registry=registry,
                lease_ttl_seconds=lease_ttl_seconds,
            )
        )
    return outcomes


def dry_run(
    session: Session,
    template: SopTemplate,
    clock: Clock,
    registry: NamedQueryRegistry,
    scheduled_for: datetime | None = None,
) -> dict:
    """What the next real run would create, without creating anything.

    No lease is taken and no row is written: a dry-run is read only, so the
    workbench can preview safely while another worker is mid batch.
    """

    now = clock.now()
    config = validate_trigger_config(template.trigger_config, registry)
    planned_for = scheduled_for or template.next_run_at or config.schedule.next_after(now)
    result = scan_objects(
        session=session,
        org_id=template.org_id,
        template_id=template.id,
        spec=config.scan,
        registry=registry,
        reference_date=now.date(),
        now=now,
    )
    return {
        "template_id": str(template.id),
        "scheduled_for": planned_for.astimezone(timezone.utc).isoformat(),
        "cron": config.schedule.cron.expression,
        "timezone": str(config.schedule.timezone),
        "named_query": config.scan.named_query,
        "params": config.scan.params,
        "object_type": config.scan.object_type,
        "dedupe_window_days": config.scan.dedupe_window_days,
        "would_create": [
            {"object_key": hit.object_key, "object_label": hit.label}
            for hit in result.eligible
        ],
        "deduped": [
            {
                "object_key": hit.object_key,
                "object_label": hit.label,
                "last_triggered_at": hit.last_triggered_at.astimezone(timezone.utc).isoformat()
                if hit.last_triggered_at
                else None,
            }
            for hit in result.skipped
        ],
        "counts": {"would_create": len(result.eligible), "deduped": len(result.skipped)},
    }
