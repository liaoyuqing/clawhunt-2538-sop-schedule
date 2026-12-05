from __future__ import annotations

from typing import Any


class ConfigRejected(ValueError):
    """Configuration rejected before it is persisted.

    Every rejection carries a stable machine code so the API can answer 422
    with a body the calling workbench can switch on, and so the tests assert
    the exact refusal instead of only the status code.
    """

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}

    def as_body(self) -> dict[str, Any]:
        return {"error": self.code, "message": self.message, "details": self.details}


class SqlInConfiguration(ConfigRejected):
    def __init__(self, field: str, token: str) -> None:
        super().__init__(
            "sql_not_allowed",
            "trigger_config must reference a registered named_query; raw SQL is not accepted",
            {"field": field, "token": token},
        )


class UnknownNamedQuery(ConfigRejected):
    def __init__(self, name: str, available: list[str]) -> None:
        super().__init__(
            "unknown_named_query",
            "named_query is not registered on this server",
            {"named_query": name, "available": available},
        )


class UnknownQueryParam(ConfigRejected):
    def __init__(self, named_query: str, param: str, allowed: list[str]) -> None:
        super().__init__(
            "unknown_query_param",
            "named_query does not declare this parameter",
            {"named_query": named_query, "param": param, "allowed": allowed},
        )


class InvalidQueryParam(ConfigRejected):
    def __init__(self, named_query: str, param: str, reason: str, expected: str) -> None:
        super().__init__(
            "invalid_query_param",
            "named_query parameter failed validation",
            {"named_query": named_query, "param": param, "reason": reason, "expected": expected},
        )


class InvalidSchedule(ConfigRejected):
    def __init__(self, reason: str, details: dict[str, Any] | None = None) -> None:
        super().__init__("invalid_schedule", reason, details or {})


class UnknownTemplate(LookupError):
    pass
