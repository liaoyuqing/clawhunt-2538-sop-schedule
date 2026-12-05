"""initial SOP schedule tables

Revision ID: 0001_sop_schedule
Revises:
Create Date: 2026-12-05
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001_sop_schedule"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sop_template",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("trigger_type", sa.String(length=20), nullable=False),
        sa.Column("trigger_config", postgresql.JSONB(), nullable=False),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status in ('active', 'paused', 'archived')", name="ck_sop_template_status"),
    )
    op.create_index("ix_sop_template_org_id", "sop_template", ["org_id"])
    op.create_index("ix_sop_template_site_id", "sop_template", ["site_id"])
    op.create_index("ix_sop_template_due", "sop_template", ["status", "next_run_at"])

    op.create_table(
        "sop_instance",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("template_id", sa.Uuid(), sa.ForeignKey("sop_template.id", ondelete="CASCADE"), nullable=False),
        sa.Column("object_type", sa.String(length=40), nullable=False),
        sa.Column("object_key", sa.String(length=120), nullable=False),
        sa.Column("object_label", sa.String(length=200), nullable=True),
        sa.Column("scheduled_for", sa.DateTime(timezone=True), nullable=False),
        sa.Column("triggered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("trigger_source", sa.String(length=20), nullable=False),
        sa.Column("named_query", sa.String(length=200), nullable=False),
    )
    op.create_index("ix_sop_instance_org_id", "sop_instance", ["org_id"])
    op.create_index("ix_sop_instance_site_id", "sop_instance", ["site_id"])
    op.create_index(
        "ix_sop_instance_dedupe",
        "sop_instance",
        ["org_id", "template_id", "object_type", "object_key", "triggered_at"],
    )

    op.create_table(
        "sop_scheduler_lease",
        sa.Column("lease_key", sa.String(length=200), primary_key=True),
        sa.Column("owner", sa.String(length=120), nullable=False),
        sa.Column("acquired_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fence", sa.Integer(), nullable=False),
    )

    op.create_table(
        "sop_scheduler_run",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("template_id", sa.Uuid(), nullable=False),
        sa.Column("scheduled_for", sa.DateTime(timezone=True), nullable=False),
        sa.Column("owner", sa.String(length=120), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_count", sa.Integer(), nullable=False),
        sa.Column("skipped_count", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.UniqueConstraint("template_id", "scheduled_for", name="uq_sop_scheduler_run_batch"),
    )

    op.create_table(
        "sop_scan_object",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("object_type", sa.String(length=40), nullable=False),
        sa.Column("object_key", sa.String(length=120), nullable=False),
        sa.Column("label", sa.String(length=200), nullable=True),
        sa.Column("membership_expires_on", sa.Date(), nullable=True),
        sa.Column("health_score", sa.Integer(), nullable=True),
        sa.Column("health_score_prev", sa.Integer(), nullable=True),
        sa.Column("owner_role", sa.String(length=40), nullable=True),
        sa.Column("last_maintenance_on", sa.Date(), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("org_id", "object_type", "object_key", name="uq_sop_scan_object_key"),
    )
    op.create_index("ix_sop_scan_object_org_id", "sop_scan_object", ["org_id"])
    op.create_index("ix_sop_scan_object_type", "sop_scan_object", ["org_id", "object_type"])


def downgrade() -> None:
    op.drop_table("sop_scan_object")
    op.drop_table("sop_scheduler_run")
    op.drop_table("sop_scheduler_lease")
    op.drop_table("sop_instance")
    op.drop_table("sop_template")
