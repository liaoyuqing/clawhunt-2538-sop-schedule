from __future__ import annotations

import os
from dataclasses import dataclass


class ConfigurationError(RuntimeError):
    """Raised when a required environment variable is missing or malformed."""


@dataclass(frozen=True)
class Settings:
    """Runtime settings. Every value comes from the environment, never from code."""

    database_url: str
    db_schema: str | None = None
    lease_ttl_seconds: int = 120
    service_name: str = "sop-schedule"

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "Settings":
        source = os.environ if env is None else env
        url = (source.get("SOP_DATABASE_URL") or "").strip()
        if not url:
            raise ConfigurationError(
                "SOP_DATABASE_URL is required (postgresql+psycopg://USER:PASSWORD@HOST:PORT/DBNAME)"
            )
        schema = (source.get("SOP_DB_SCHEMA") or "").strip() or None
        raw_ttl = (source.get("SOP_LEASE_TTL_SECONDS") or "120").strip()
        try:
            ttl = int(raw_ttl)
        except ValueError as exc:
            raise ConfigurationError("SOP_LEASE_TTL_SECONDS must be an integer") from exc
        if ttl <= 0:
            raise ConfigurationError("SOP_LEASE_TTL_SECONDS must be positive")
        return cls(database_url=url, db_schema=schema, lease_ttl_seconds=ttl)
