from __future__ import annotations

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker


def make_engine(database_url: str, schema: str | None = None, **kwargs) -> Engine:
    """Build an engine bound to one PostgreSQL schema.

    The schema is applied through the connection search_path so the ORM models
    stay schema agnostic and the same code can run against a per-test schema.
    """

    connect_args = dict(kwargs.pop("connect_args", {}))
    if schema:
        existing = connect_args.get("options")
        clause = "-csearch_path=" + schema + ",public"
        connect_args["options"] = (existing + " " + clause).strip() if existing else clause
    return create_engine(
        database_url,
        pool_pre_ping=True,
        future=True,
        connect_args=connect_args,
        **kwargs,
    )


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)
