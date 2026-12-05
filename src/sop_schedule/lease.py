"""Database lease that keeps one scheduled batch single owner.

The lease is a single row keyed by the batch key. Acquiring it is one
statement, so two processes racing for the same key are serialised by the
database itself: the winner's INSERT ... ON CONFLICT re-evaluates the expiry
predicate under the row lock it just took, and the loser's statement matches
no row, so it returns nothing. Nothing here depends on application level
locking, file locks or Redis, so a second worker on another machine gets the
same guarantee.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from .models import SchedulerLease


@dataclass(frozen=True)
class LeaseToken:
    key: str
    owner: str
    fence: int
    expires_at: datetime


def _utc(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        raise ValueError("lease timestamps must be timezone aware")
    return moment.astimezone(timezone.utc)


def acquire(
    session: Session,
    key: str,
    owner: str,
    now: datetime,
    ttl_seconds: int,
) -> LeaseToken | None:
    """Try to take the lease. Returns None when another worker holds it."""

    moment = _utc(now)
    expires = moment + timedelta(seconds=ttl_seconds)
    stmt = (
        pg_insert(SchedulerLease)
        .values(
            lease_key=key,
            owner=owner,
            acquired_at=moment,
            expires_at=expires,
            fence=1,
        )
        .on_conflict_do_update(
            index_elements=[SchedulerLease.lease_key],
            set_={
                "owner": owner,
                "acquired_at": moment,
                "expires_at": expires,
                "fence": SchedulerLease.fence + 1,
            },
            where=SchedulerLease.expires_at <= moment,
        )
        .returning(SchedulerLease.lease_key, SchedulerLease.owner, SchedulerLease.fence)
    )
    row = session.execute(stmt).first()
    if row is None:
        return None
    return LeaseToken(key=row.lease_key, owner=row.owner, fence=row.fence, expires_at=expires)


def still_owned(session: Session, token: LeaseToken, now: datetime) -> bool:
    """True when the token is still the live owner; guards a long batch."""

    moment = _utc(now)
    stmt = select(SchedulerLease.fence).where(
        SchedulerLease.lease_key == token.key,
        SchedulerLease.owner == token.owner,
        SchedulerLease.fence == token.fence,
        SchedulerLease.expires_at > moment,
    )
    return session.execute(stmt).first() is not None


def renew(session: Session, token: LeaseToken, now: datetime, ttl_seconds: int) -> bool:
    moment = _utc(now)
    stmt = (
        update(SchedulerLease)
        .where(
            SchedulerLease.lease_key == token.key,
            SchedulerLease.owner == token.owner,
            SchedulerLease.fence == token.fence,
        )
        .values(expires_at=moment + timedelta(seconds=ttl_seconds))
    )
    return session.execute(stmt).rowcount == 1


def release(session: Session, token: LeaseToken, now: datetime) -> None:
    """Give the lease back by expiring the row now; the fence keeps rising."""

    moment = _utc(now)
    session.execute(
        update(SchedulerLease)
        .where(
            SchedulerLease.lease_key == token.key,
            SchedulerLease.owner == token.owner,
            SchedulerLease.fence == token.fence,
        )
        .values(expires_at=moment)
    )


def drop(session: Session, key: str) -> None:
    """Test helper: remove the lease row entirely."""

    session.execute(delete(SchedulerLease).where(SchedulerLease.lease_key == key))


def lease_expired_at(session: Session, key: str) -> datetime | None:
    return session.execute(
        select(SchedulerLease.expires_at).where(SchedulerLease.lease_key == key)
    ).scalar_one_or_none()
