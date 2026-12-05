"""Scan execution: run a registered named query and apply the dedupe window.

The scan is shared by the dry-run endpoint and by the real scheduler tick, so
the objects listed by a dry-run and the objects created by the next real run
come from exactly the same function with the same inputs.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import ScanObject, SopInstance
from .registry import NamedQueryRegistry, ScanContext
from .trigger_config import ScanSpec


@dataclass(frozen=True)
class ScanHit:
    object_key: str
    label: str | None
    last_triggered_at: datetime | None


@dataclass(frozen=True)
class ScanResult:
    object_type: str
    named_query: str
    params: dict
    dedupe_window_days: int
    candidates: list[ScanHit]
    skipped: list[ScanHit]

    @property
    def eligible(self) -> list[ScanHit]:
        return list(self.candidates)


def scan_objects(
    session: Session,
    org_id: uuid.UUID,
    template_id: uuid.UUID,
    spec: ScanSpec,
    registry: NamedQueryRegistry,
    reference_date: date,
    now: datetime,
) -> ScanResult:
    """Resolve the registered query, then split objects into eligible and deduped.

    Dedupe rule: an object is skipped when this template already produced an
    instance for it inside the dedupe window, measured back from now. A window
    of 0 disables the suppression entirely.

    The history deliberately includes soft deleted instances: an operator
    removing one instance must not let the next tick recreate the same work,
    otherwise a delete plus a retry loop becomes a duplicate generator. To
    re-trigger on purpose, shorten dedupe_window_days (0 disables it) or wait
    for the window to pass.
    """

    record = registry.get(spec.named_query)
    ctx = ScanContext(org_id=org_id, reference_date=reference_date)
    stmt = record.builder(spec.params, ctx).order_by(ScanObject.object_key)
    rows = session.execute(stmt).scalars().all()

    keys = [row.object_key for row in rows]
    last_seen: dict[str, datetime] = {}
    if keys and spec.dedupe_window_days > 0:
        window_start = now - timedelta(days=spec.dedupe_window_days)
        history = session.execute(
            select(SopInstance.object_key, SopInstance.triggered_at).where(
                SopInstance.org_id == org_id,
                SopInstance.template_id == template_id,
                SopInstance.object_type == spec.object_type,
                SopInstance.object_key.in_(keys),
                SopInstance.triggered_at >= window_start,
            )
        ).all()
        for object_key, triggered_at in history:
            current = last_seen.get(object_key)
            if current is None or triggered_at > current:
                last_seen[object_key] = triggered_at

    candidates: list[ScanHit] = []
    skipped: list[ScanHit] = []
    for row in rows:
        hit = ScanHit(
            object_key=row.object_key,
            label=row.label,
            last_triggered_at=last_seen.get(row.object_key),
        )
        # Eligibility is decided by the dedupe window alone: the named query has
        # already applied the business predicate.
        if hit.last_triggered_at is None or spec.dedupe_window_days == 0:
            candidates.append(hit)
        else:
            skipped.append(hit)

    return ScanResult(
        object_type=spec.object_type,
        named_query=spec.named_query,
        params=dict(spec.params),
        dedupe_window_days=spec.dedupe_window_days,
        candidates=candidates,
        skipped=skipped,
    )
