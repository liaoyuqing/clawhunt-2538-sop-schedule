"""Test harness.

Every test runs against a real PostgreSQL 16 server. The connection string is
read from SOP_TEST_DATABASE_URL (never from code) and each test session gets
its own schema, so a run leaves the database exactly as it found it.
"""

from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from sop_schedule.clock import FrozenClock
from sop_schedule.models import Base
from sop_schedule.registry import NamedQueryRegistry

TEST_DB_ENV = "SOP_TEST_DATABASE_URL"


def _database_url() -> str:
    url = (os.environ.get(TEST_DB_ENV) or "").strip()
    if not url:
        pytest.skip(TEST_DB_ENV + " is not set; point it at a PostgreSQL database", allow_module_level=True)
    return url


@pytest.fixture(scope="session")
def engine():
    """Engine bound to a throwaway schema owned by this test session."""

    schema = "sop_test_" + uuid.uuid4().hex[:8]
    url = make_url(_database_url())
    admin = create_engine(url.set(drivername="postgresql+psycopg"), isolation_level="AUTOCOMMIT", future=True)
    with admin.connect() as conn:
        conn.execute(text('CREATE SCHEMA "' + schema + '"'))
    scoped = url.update_query_dict({"options": "-csearch_path=" + schema})
    test_engine = create_engine(scoped, future=True, pool_size=6, max_overflow=6)
    Base.metadata.create_all(test_engine)
    try:
        yield test_engine
    finally:
        test_engine.dispose()
        with admin.connect() as conn:
            conn.execute(text('DROP SCHEMA IF EXISTS "' + schema + '" CASCADE'))
        admin.dispose()


@pytest.fixture(autouse=True)
def clean_tables(engine):
    """Every test starts from an empty schema so fixtures never leak between tests."""

    with engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE TABLE "
                + ", ".join('"' + table.name + '"' for table in Base.metadata.sorted_tables)
                + " CASCADE"
            )
        )
    yield


@pytest.fixture()
def session_factory(engine):
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)


@pytest.fixture()
def session(session_factory):
    with session_factory() as db:
        yield db


@pytest.fixture()
def registry() -> NamedQueryRegistry:
    return NamedQueryRegistry.default()


@pytest.fixture()
def clock() -> FrozenClock:
    from datetime import datetime, timezone

    return FrozenClock(datetime(2026, 3, 2, 0, 0, tzinfo=timezone.utc))


@pytest.fixture()
def org_id() -> uuid.UUID:
    return uuid.UUID("11111111-2222-3333-4444-555555555555")


@pytest.fixture()
def client(session_factory, clock, registry):
    from fastapi.testclient import TestClient

    from sop_schedule.api import create_app

    app = create_app(
        session_factory=session_factory,
        registry=registry,
        clock=clock,
        lease_ttl_seconds=120,
        owner="api-test",
    )
    with TestClient(app) as test_client:
        yield test_client
