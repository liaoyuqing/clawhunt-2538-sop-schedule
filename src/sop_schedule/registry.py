"""Server-side registry of named queries.

The tenant configuration can only name a query and pass typed parameters.
The SQL itself lives here, in code, and is composed with SQLAlchemy Core
expressions; no string from the request ever reaches the database as SQL.
A configuration that carries a query body, or a parameter the registry does
not declare, is rejected with a 422 before anything is stored.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Callable

from sqlalchemy import Select, and_, select

from .errors import (
    InvalidQueryParam,
    SqlInConfiguration,
    UnknownNamedQuery,
    UnknownQueryParam,
)
from .models import ScanObject

# Keys that would indicate somebody trying to smuggle a query body or a SQL
# fragment through the configuration instead of naming a registered query.
# Keys that would indicate somebody smuggling a query body through the
# configuration. "expression" is deliberately absent: a cron schedule has its
# own expression field and is validated as a cron, not as SQL.
SQL_BEARING_KEYS = (
    "sql",
    "query",
    "statement",
    "where",
    "filter",
    "select",
    "raw_sql",
    "predicate",
)

_SQL_PATTERN = re.compile(
    r"(\bselect\b|\binsert\b|\bupdate\b|\bdelete\b|\bdrop\b|\btruncate\b"
    r"|\bunion\b|\bfrom\b\s+\w|--|/\*|;\s*$)",
    re.IGNORECASE,
)

_PARAM_NAME = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


@dataclass(frozen=True)
class ParamSpec:
    """Declared parameter of one named query."""

    name: str
    kind: str
    minimum: int = 0
    maximum: int = 100_000
    default: Any = None

    def coerce(self, query_name: str, raw: Any) -> Any:
        if self.kind == "int":
            if isinstance(raw, bool) or not isinstance(raw, int):
                raise InvalidQueryParam(query_name, self.name, "not an integer", "integer")
            if raw < self.minimum or raw > self.maximum:
                raise InvalidQueryParam(
                    query_name,
                    self.name,
                    "out of range",
                    "integer between %d and %d" % (self.minimum, self.maximum),
                )
            return raw
        if self.kind == "role":
            if not isinstance(raw, str) or not _PARAM_NAME.match(raw.lower()):
                raise InvalidQueryParam(
                    query_name, self.name, "not a role token", "lowercase role token"
                )
            return raw.lower()
        raise InvalidQueryParam(
            query_name, self.name, "unsupported parameter kind", "int or role"
        )


@dataclass(frozen=True)
class NamedQuery:
    """One registered scan query.

    The builder receives the already coerced parameters plus the scan context
    (organization and reference date) and returns a SQLAlchemy select over
    ScanObject. The builder is the only place that knows the predicate, so an
    operator cannot alter the shape of the query from configuration.
    """

    name: str
    description: str
    object_type: str
    builder: Callable[[dict[str, Any], "ScanContext"], Select] = field(repr=False)
    params: tuple[ParamSpec, ...] = ()

    def defaults(self) -> dict[str, Any]:
        return {p.name: p.default for p in self.params if p.default is not None}

    def declared(self) -> list[str]:
        return [p.name for p in self.params]


@dataclass(frozen=True)
class ScanContext:
    org_id: Any
    reference_date: date


def _active(ctx: ScanContext) -> Any:
    return and_(
        ScanObject.org_id == ctx.org_id,
        ScanObject.deleted_at.is_(None),
        ScanObject.active.is_(True),
    )


def _membership_expiring(params: dict[str, Any], ctx: ScanContext) -> Select:
    horizon = ctx.reference_date + timedelta(days=int(params["days"]))
    return select(ScanObject).where(
        _active(ctx),
        ScanObject.object_type == "member",
        ScanObject.membership_expires_on.is_not(None),
        ScanObject.membership_expires_on >= ctx.reference_date,
        ScanObject.membership_expires_on <= horizon,
    )


def _health_score_dropped(params: dict[str, Any], ctx: ScanContext) -> Select:
    points = int(params["points"])
    return select(ScanObject).where(
        _active(ctx),
        ScanObject.object_type == "member",
        ScanObject.health_score.is_not(None),
        ScanObject.health_score_prev.is_not(None),
        ScanObject.health_score_prev - ScanObject.health_score >= points,
    )


def _monthly_maintenance(params: dict[str, Any], ctx: ScanContext) -> Select:
    role = params["owner_role"]
    month_start = ctx.reference_date.replace(day=1)
    return select(ScanObject).where(
        _active(ctx),
        ScanObject.object_type == "member",
        ScanObject.owner_role == role,
        (ScanObject.last_maintenance_on.is_(None))
        | (ScanObject.last_maintenance_on < month_start),
    )


class NamedQueryRegistry:
    """Immutable registry; the API exposes its catalogue read only."""

    def __init__(self, queries: list[NamedQuery]) -> None:
        self._queries = {q.name: q for q in queries}

    @classmethod
    def default(cls) -> "NamedQueryRegistry":
        return cls(
            [
                NamedQuery(
                    name="membership_expiring_within",
                    description="Members whose membership expires inside the given horizon.",
                    object_type="member",
                    params=(ParamSpec("days", "int", 1, 365, 90),),
                    builder=_membership_expiring,
                ),
                NamedQuery(
                    name="health_score_dropped",
                    description="Members whose health score fell by at least N points.",
                    object_type="member",
                    params=(ParamSpec("points", "int", 1, 100, 10),),
                    builder=_health_score_dropped,
                ),
                NamedQuery(
                    name="monthly_maintenance",
                    description="Members owned by a role without maintenance this month.",
                    object_type="member",
                    params=(ParamSpec("owner_role", "role", default="steward"),),
                    builder=_monthly_maintenance,
                ),
            ]
        )

    def names(self) -> list[str]:
        return sorted(self._queries)

    def get(self, name: str) -> NamedQuery:
        query = self._queries.get(name)
        if query is None:
            raise UnknownNamedQuery(name, self.names())
        return query

    def catalogue(self) -> list[dict[str, Any]]:
        return [
            {
                "name": q.name,
                "description": q.description,
                "object_type": q.object_type,
                "params": [
                    {
                        "name": p.name,
                        "type": p.kind,
                        "minimum": p.minimum if p.kind == "int" else None,
                        "maximum": p.maximum if p.kind == "int" else None,
                        "default": p.default,
                    }
                    for p in q.params
                ],
            }
            for q in sorted(self._queries.values(), key=lambda item: item.name)
        ]

    def resolve(
        self, name: str, raw_params: dict[str, Any] | None
    ) -> tuple[NamedQuery, dict[str, Any]]:
        """Bind and type check parameters, or raise a 422 shaped error."""

        query = self.get(name)
        supplied = dict(raw_params or {})
        for key in supplied:
            if key not in query.declared():
                raise UnknownQueryParam(query.name, key, query.declared())
        bound = query.defaults()
        for spec in query.params:
            if spec.name in supplied:
                bound[spec.name] = spec.coerce(query.name, supplied[spec.name])
        for spec in query.params:
            if spec.name not in bound:
                raise InvalidQueryParam(
                    query.name, spec.name, "missing required parameter", "value"
                )
        return query, bound


def assert_no_sql(value: Any, field_path: str) -> None:
    """Reject configuration that tries to carry a query body.

    Walks the whole scan object; the check is deliberately strict because the
    platform rule is that a saved configuration never contains SQL.
    """

    if isinstance(value, dict):
        for key, item in value.items():
            lowered = str(key).strip().lower()
            if lowered in SQL_BEARING_KEYS:
                raise SqlInConfiguration(field_path + "." + str(key), lowered)
            assert_no_sql(item, field_path + "." + str(key))
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            assert_no_sql(item, "%s[%d]" % (field_path, index))
        return
    if isinstance(value, str):
        if _SQL_PATTERN.search(value):
            raise SqlInConfiguration(field_path, value[:80])


def parse_reference_date(value: datetime | date | None) -> date:
    if value is None:
        return datetime.now().date()
    if isinstance(value, datetime):
        return value.date()
    return value
