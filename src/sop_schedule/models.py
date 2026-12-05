from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class TenantMixin:
    """Columns every business table carries in this platform."""

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    site_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=utcnow
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SopTemplate(TenantMixin, Base):
    """A SOP template plus its schedule trigger configuration."""

    __tablename__ = "sop_template"

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    trigger_type: Mapped[str] = mapped_column(String(20), nullable=False, default="schedule")
    trigger_config: Mapped[dict] = mapped_column(JSONB, nullable=False)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("status in ('active', 'paused', 'archived')", name="ck_sop_template_status"),
        Index("ix_sop_template_due", "status", "next_run_at"),
    )


class SopInstance(TenantMixin, Base):
    """One SOP instance created for one scanned object."""

    __tablename__ = "sop_instance"

    template_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sop_template.id", ondelete="CASCADE"), nullable=False
    )
    object_type: Mapped[str] = mapped_column(String(40), nullable=False)
    object_key: Mapped[str] = mapped_column(String(120), nullable=False)
    object_label: Mapped[str | None] = mapped_column(String(200), nullable=True)
    scheduled_for: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    triggered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    trigger_source: Mapped[str] = mapped_column(String(20), nullable=False, default="schedule")
    named_query: Mapped[str] = mapped_column(String(200), nullable=False)

    __table_args__ = (
        Index(
            "ix_sop_instance_dedupe",
            "org_id",
            "template_id",
            "object_type",
            "object_key",
            "triggered_at",
        ),
    )


class SchedulerLease(Base):
    """Single-row-per-key lease table guarding a scheduled batch."""

    __tablename__ = "sop_scheduler_lease"

    lease_key: Mapped[str] = mapped_column(String(200), primary_key=True)
    owner: Mapped[str] = mapped_column(String(120), nullable=False)
    acquired_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    fence: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class SchedulerRun(Base):
    """Idempotency record: one row per (template, scheduled occurrence)."""

    __tablename__ = "sop_scheduler_run"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    template_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    scheduled_for: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    owner: Mapped[str] = mapped_column(String(120), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    skipped_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="running")

    __table_args__ = (
        UniqueConstraint("template_id", "scheduled_for", name="uq_sop_scheduler_run_batch"),
    )


class ScanObject(Base):
    """Read model projected from the upstream CRM / customer data platform.

    This table stands in for the S2-INFRA sync job: the real deployment fills
    it from the upstream member and account services, the delivered tests fill
    it directly so the scan logic is exercised without the upstream.
    """

    __tablename__ = "sop_scan_object"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    object_type: Mapped[str] = mapped_column(String(40), nullable=False)
    object_key: Mapped[str] = mapped_column(String(120), nullable=False)
    label: Mapped[str | None] = mapped_column(String(200), nullable=True)
    membership_expires_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    health_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    health_score_prev: Mapped[int | None] = mapped_column(Integer, nullable=True)
    owner_role: Mapped[str | None] = mapped_column(String(40), nullable=True)
    last_maintenance_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("org_id", "object_type", "object_key", name="uq_sop_scan_object_key"),
        Index("ix_sop_scan_object_type", "org_id", "object_type"),
    )
