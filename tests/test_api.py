"""HTTP contract: the 422 refusal path and the dry-run endpoint."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from factories import make_member, make_template, membership_config
from sop_schedule.models import SopInstance

CRON_INSTANT = datetime(2026, 3, 2, 1, 0, tzinfo=timezone.utc)
ORG = uuid.UUID("11111111-2222-3333-4444-555555555555")


def test_named_query_catalogue_is_exposed(client):
    response = client.get("/api/sop/named-queries")
    assert response.status_code == 200
    names = [item["name"] for item in response.json()["items"]]
    assert names == ["health_score_dropped", "membership_expiring_within", "monthly_maintenance"]
    expiring = next(item for item in response.json()["items"] if item["name"] == "membership_expiring_within")
    assert expiring["params"][0]["name"] == "days"
    assert expiring["params"][0]["default"] == 90


def test_a_sql_payload_in_scan_is_rejected_with_422(client):
    payload = {
        "name": "Injected",
        "org_id": str(ORG),
        "trigger_config": {
            "schedule": {"kind": "daily", "at": "09:00", "timezone": "Asia/Shanghai"},
            "scan": {
                "object_type": "member",
                "named_query": "SELECT object_key FROM sop_scan_object",
                "dedupe_window_days": 10,
            },
        },
    }
    response = client.post("/api/sop/templates", json=payload)
    assert response.status_code == 422
    assert response.json()["error"] == "sql_not_allowed"


def test_a_sql_where_key_is_rejected_with_422(client):
    payload = {
        "name": "Injected where",
        "org_id": str(ORG),
        "trigger_config": {
            "schedule": {"kind": "daily", "at": "09:00", "timezone": "Asia/Shanghai"},
            "scan": {
                "object_type": "member",
                "named_query": "health_score_dropped",
                "where": "1=1",
                "dedupe_window_days": 10,
            },
        },
    }
    response = client.post("/api/sop/templates", json=payload)
    assert response.status_code == 422
    assert response.json()["error"] == "sql_not_allowed"


def test_an_unregistered_query_name_is_rejected_with_422(client):
    payload = {
        "name": "Unknown query",
        "org_id": str(ORG),
        "trigger_config": membership_config(),
    }
    payload["trigger_config"]["scan"]["named_query"] = "all_members"
    response = client.post("/api/sop/templates", json=payload)
    assert response.status_code == 422
    assert response.json()["error"] == "unknown_named_query"
    assert "membership_expiring_within" in response.json()["details"]["available"]


def test_a_declared_but_wrong_typed_parameter_is_rejected_with_422(client):
    payload = {
        "name": "Bad param",
        "org_id": str(ORG),
        "trigger_config": membership_config(),
    }
    payload["trigger_config"]["scan"]["params"] = {"days": "ninety"}
    response = client.post("/api/sop/templates", json=payload)
    assert response.status_code == 422
    assert response.json()["error"] == "invalid_query_param"


def test_a_valid_template_is_created_and_normalised(client):
    payload = {
        "name": "Renewal reminder",
        "org_id": str(ORG),
        "trigger_config": membership_config(days=60, window=30, expression="0 9 * * 1"),
    }
    response = client.post("/api/sop/templates", json=payload)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["normalized"]["cron"] == "0 9 * * 1"
    assert body["normalized"]["source"] == "cron"
    assert body["next_run_at"] is not None


def test_dry_run_returns_the_plan_and_creates_no_instance(client, session, clock):
    for key, expires in {"M-501": date(2026, 3, 10), "M-502": date(2026, 7, 1)}.items():
        make_member(session, ORG, key, expires_on=expires)
    template = make_template(
        session, ORG, membership_config(days=30, window=30), next_run_at=CRON_INSTANT
    )
    session.commit()
    clock.set(CRON_INSTANT)

    response = client.post("/api/sop/templates/%s/schedule/dry-run" % template.id, json={})
    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["object_key"] for item in body["would_create"]] == ["M-501"]
    assert body["counts"] == {"would_create": 1, "deduped": 0}
    assert session.execute(select(SopInstance)).scalars().all() == []


def test_dry_run_reports_deduped_objects_with_their_last_trigger(client, session, clock):
    make_member(session, ORG, "M-510", expires_on=date(2026, 3, 10))
    template = make_template(
        session, ORG, membership_config(days=30, window=30), next_run_at=CRON_INSTANT
    )
    session.commit()

    clock.set(CRON_INSTANT)
    client.post("/api/sop/scheduler/tick")
    clock.advance(days=1)
    session.refresh(template)
    template.next_run_at = clock.now()
    session.commit()

    response = client.post("/api/sop/templates/%s/schedule/dry-run" % template.id, json={})
    body = response.json()
    assert body["counts"] == {"would_create": 0, "deduped": 1}
    assert body["deduped"][0]["object_key"] == "M-510"
    assert body["deduped"][0]["last_triggered_at"].startswith("2026-03-02T01:00")


def test_tick_endpoint_runs_the_due_template(client, session, clock):
    make_member(session, ORG, "M-520", expires_on=date(2026, 3, 10))
    make_template(session, ORG, membership_config(days=30, window=30), next_run_at=CRON_INSTANT)
    session.commit()
    clock.set(CRON_INSTANT)

    response = client.post("/api/sop/scheduler/tick")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["outcomes"][0]["status"] == "created"
    assert body["outcomes"][0]["created"] == 1

    instances = client.get("/api/sop/templates/%s/instances" % body["outcomes"][0]["template_id"])
    assert [row["object_key"] for row in instances.json()["items"]] == ["M-520"]


def test_patching_a_template_with_sql_is_rejected_and_the_old_config_survives(client, session, clock):
    template = make_template(
        session, ORG, membership_config(days=30, window=30), next_run_at=CRON_INSTANT
    )
    session.commit()

    response = client.patch(
        "/api/sop/templates/%s" % template.id,
        json={
            "trigger_config": {
                "schedule": {"kind": "daily", "at": "09:00", "timezone": "UTC"},
                "scan": {
                    "object_type": "member",
                    "named_query": "health_score_dropped",
                    "sql": "select 1",
                    "dedupe_window_days": 0,
                },
            }
        },
    )
    assert response.status_code == 422
    session.expire_all()
    stored = session.get(type(template), template.id)
    assert stored.trigger_config["scan"]["named_query"] == "membership_expiring_within"


def test_unknown_template_is_404(client):
    response = client.get("/api/sop/templates/%s" % uuid.uuid4())
    assert response.status_code == 404
