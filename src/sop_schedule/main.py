"""Process entry point: reads settings from the environment and builds the app."""

from __future__ import annotations

import os

from .api import create_app
from .config import Settings
from .db import make_engine, make_session_factory
from .registry import NamedQueryRegistry


def build_app():
    settings = Settings.from_env()
    engine = make_engine(settings.database_url, settings.db_schema)
    factory = make_session_factory(engine)
    return create_app(
        session_factory=factory,
        registry=NamedQueryRegistry.default(),
        lease_ttl_seconds=settings.lease_ttl_seconds,
        owner=os.environ.get("SOP_WORKER_NAME", "worker-1"),
        ops_token=os.environ.get("SOP_OPS_TOKEN") or None,
    )


app = build_app()
