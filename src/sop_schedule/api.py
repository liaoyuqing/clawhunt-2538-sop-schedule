"""FastAPI surface for the SOP scheduled trigger.

Routes:

    GET  /api/sop/named-queries                     registry catalogue
    POST /api/sop/templates                         create a template
    PATCH /api/sop/templates/{id}                   update name / status / config
    GET  /api/sop/templates/{id}                    read one template
    POST /api/sop/templates/{id}/schedule/dry-run    preview, create nothing
    POST /api/sop/scheduler/tick                    run one pass (ops / cron driver)

The tick route exists because S2-INFRA owns the deployment wiring: the
helm chart calls an authenticated ops endpoint on a fixed 30s beat, or runs
the same function from a celery beat entry. Either way the lease and the run
row make duplicate beats harmless.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import lease as lease_mod
from .clock import Clock, SystemClock
from .errors import ConfigRejected, UnknownTemplate
from .models import SopInstance, SopTemplate
from .registry import NamedQueryRegistry
from .schemas import DryRunRequest, TemplateCreate, TemplateOut, TemplatePatch
from .scheduler import dry_run as run_dry_run
from .scheduler import tick as run_tick
from .trigger_config import describe, first_run_at, validate_trigger_config


def _iso(moment: datetime | None) -> str | None:
    return moment.astimezone(timezone.utc).isoformat() if moment else None


def create_app(
    session_factory,
    registry: NamedQueryRegistry,
    clock: Clock | None = None,
    lease_ttl_seconds: int = 120,
    owner: str = "api",
    ops_token: str | None = None,
) -> FastAPI:
    app = FastAPI(title="SOP scheduled trigger", version="0.1.0")
    app.state.clock = clock or SystemClock()
    app.state.registry = registry
    app.state.session_factory = session_factory
    app.state.lease_ttl_seconds = lease_ttl_seconds
    app.state.owner = owner

    def get_session(request: Request):
        factory = request.app.state.session_factory
        session = factory()
        try:
            yield session
        finally:
            session.close()

    def rejection(exc: ConfigRejected) -> JSONResponse:
        return JSONResponse(status_code=422, content=exc.as_body())

    def get_template(session: Session, template_id: str) -> SopTemplate:
        try:
            parsed = uuid.UUID(template_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="template not found") from exc
        template = session.get(SopTemplate, parsed)
        if template is None or template.deleted_at is not None:
            raise HTTPException(status_code=404, detail="template not found")
        return template

    def template_payload(template: SopTemplate) -> dict:
        config = validate_trigger_config(template.trigger_config, registry)
        return {
            "id": str(template.id),
            "org_id": str(template.org_id),
            "name": template.name,
            "status": template.status,
            "trigger_config": template.trigger_config,
            "normalized": describe(config),
            "next_run_at": _iso(template.next_run_at),
        }

    @app.get("/api/sop/named-queries")
    def named_queries() -> dict:
        return {"items": registry.catalogue()}

    @app.post("/api/sop/templates", status_code=201)
    def create_template(payload: TemplateCreate):
        try:
            config = validate_trigger_config(payload.trigger_config, registry)
        except ConfigRejected as exc:
            return rejection(exc)
        now = app.state.clock.now()
        with session_factory() as session:
            template = SopTemplate(
                org_id=uuid.UUID(payload.org_id),
                site_id=uuid.UUID(payload.site_id) if payload.site_id else None,
                name=payload.name,
                status="active",
                trigger_type="schedule",
                trigger_config=payload.trigger_config,
                next_run_at=first_run_at(config, now),
            )
            session.add(template)
            session.commit()
            session.refresh(template)
            return template_payload(template)

    @app.get("/api/sop/templates/{template_id}")
    def read_template(template_id: str, session: Session = Depends(get_session)):
        template = get_template(session, template_id)
        return template_payload(template)

    @app.patch("/api/sop/templates/{template_id}")
    def patch_template(template_id: str, payload: TemplatePatch, session: Session = Depends(get_session)):
        template = get_template(session, template_id)
        if payload.name is not None:
            template.name = payload.name
        if payload.status is not None:
            if payload.status not in ("active", "paused", "archived"):
                raise HTTPException(status_code=422, detail="status must be active, paused or archived")
            template.status = payload.status
        if payload.trigger_config is not None:
            try:
                config = validate_trigger_config(payload.trigger_config, registry)
            except ConfigRejected as exc:
                return rejection(exc)
            template.trigger_config = payload.trigger_config
            template.next_run_at = first_run_at(config, app.state.clock.now())
        session.commit()
        session.refresh(template)
        return template_payload(template)

    @app.post("/api/sop/templates/{template_id}/schedule/dry-run")
    def dry_run(template_id: str, payload: DryRunRequest | None = None, session: Session = Depends(get_session)):
        template = get_template(session, template_id)
        try:
            result = run_dry_run(
                session=session,
                template=template,
                clock=app.state.clock,
                registry=registry,
                scheduled_for=payload.scheduled_for if payload else None,
            )
        except ConfigRejected as exc:
            return rejection(exc)
        return result

    @app.get("/api/sop/templates/{template_id}/instances")
    def list_instances(template_id: str, session: Session = Depends(get_session)):
        template = get_template(session, template_id)
        rows = session.execute(
            select(SopInstance)
            .where(SopInstance.template_id == template.id, SopInstance.deleted_at.is_(None))
            .order_by(SopInstance.object_key, SopInstance.triggered_at)
        ).scalars()
        return {
            "items": [
                {
                    "id": str(row.id),
                    "object_type": row.object_type,
                    "object_key": row.object_key,
                    "object_label": row.object_label,
                    "scheduled_for": _iso(row.scheduled_for),
                    "triggered_at": _iso(row.triggered_at),
                    "status": row.status,
                    "named_query": row.named_query,
                }
                for row in rows
            ]
        }

    @app.post("/api/sop/scheduler/tick")
    def tick(request: Request, x_ops_token: str | None = Header(default=None)):
        if ops_token and x_ops_token != ops_token:
            raise HTTPException(status_code=401, detail="ops token required")
        with session_factory() as session:
            outcomes = run_tick(
                session=session,
                clock=app.state.clock,
                registry=registry,
                owner=app.state.owner,
                lease_ttl_seconds=app.state.lease_ttl_seconds,
            )
            return {
                "outcomes": [
                    {
                        "template_id": str(item.template_id),
                        "scheduled_for": _iso(item.scheduled_for),
                        "status": item.status,
                        "created": item.created,
                        "skipped": item.skipped,
                        "object_keys": item.object_keys,
                    }
                    for item in outcomes
                ]
            }

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok"}

    @app.exception_handler(UnknownTemplate)
    def _unknown_template(_request: Request, exc: UnknownTemplate):  # pragma: no cover
        return JSONResponse(status_code=404, content={"error": "template_not_found", "message": str(exc)})

    return app
