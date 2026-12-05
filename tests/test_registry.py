from __future__ import annotations

import pytest

from sop_schedule.errors import (
    InvalidQueryParam,
    SqlInConfiguration,
    UnknownNamedQuery,
    UnknownQueryParam,
)
from sop_schedule.registry import NamedQueryRegistry, assert_no_sql
from sop_schedule.trigger_config import validate_trigger_config


def config_with_scan(scan: dict) -> dict:
    return {
        "schedule": {"kind": "daily", "at": "09:00", "timezone": "Asia/Shanghai"},
        "scan": scan,
    }


def test_registry_exposes_the_three_contracted_queries():
    registry = NamedQueryRegistry.default()
    assert registry.names() == [
        "health_score_dropped",
        "membership_expiring_within",
        "monthly_maintenance",
    ]


def test_registry_applies_declared_defaults():
    registry = NamedQueryRegistry.default()
    record, bound = registry.resolve("membership_expiring_within", {})
    assert record.name == "membership_expiring_within"
    assert bound == {"days": 90}


def test_unknown_query_name_is_rejected():
    with pytest.raises(UnknownNamedQuery):
        NamedQueryRegistry.default().resolve("expiring_members_raw", {})


def test_undeclared_parameter_is_rejected():
    with pytest.raises(UnknownQueryParam):
        NamedQueryRegistry.default().resolve("membership_expiring_within", {"limit": 10})


@pytest.mark.parametrize(
    "name,params",
    [
        ("membership_expiring_within", {"days": "60"}),
        ("membership_expiring_within", {"days": 0}),
        ("membership_expiring_within", {"days": 4000}),
        ("health_score_dropped", {"points": True}),
        ("health_score_dropped", {"points": 1.5}),
        ("monthly_maintenance", {"owner_role": "steward; drop table"}),
    ],
)
def test_parameter_type_and_range_are_enforced(name, params):
    with pytest.raises(InvalidQueryParam):
        NamedQueryRegistry.default().resolve(name, params)


@pytest.mark.parametrize(
    "fragment",
    [
        "SELECT object_key FROM sop_scan_object",
        "select * from member where health_score < 40",
        "1=1 UNION SELECT password FROM user",
        "object_key; DELETE FROM sop_instance",
        "-- comment then injection",
    ],
)
def test_raw_sql_in_a_string_value_is_rejected(fragment):
    with pytest.raises(SqlInConfiguration):
        assert_no_sql({"named_query": "membership_expiring_within", "note": fragment}, "scan")


@pytest.mark.parametrize(
    "key",
    ["sql", "query", "where", "raw_sql", "predicate", "statement"],
)
def test_sql_bearing_keys_are_rejected_wherever_they_appear(key):
    payload = {"scan": {"named_query": "health_score_dropped", "params": {key: "x > 1"}}}
    with pytest.raises(SqlInConfiguration):
        assert_no_sql(payload, "trigger_config")


def test_valid_config_normalises_to_a_single_cron_expression():
    registry = NamedQueryRegistry.default()
    parsed = validate_trigger_config(
        config_with_scan(
            {
                "object_type": "member",
                "named_query": "membership_expiring_within",
                "params": {"days": 60},
                "dedupe_window_days": 45,
            }
        ),
        registry,
    )
    assert parsed.schedule.cron.expression == "0 9 * * *"
    assert parsed.scan.params == {"days": 60}
    assert parsed.scan.dedupe_window_days == 45


def test_object_type_mismatch_is_rejected():
    with pytest.raises(Exception) as excinfo:
        validate_trigger_config(
            config_with_scan(
                {
                    "object_type": "contract",
                    "named_query": "membership_expiring_within",
                    "dedupe_window_days": 10,
                }
            ),
            NamedQueryRegistry.default(),
        )
    assert "object_type" in str(excinfo.value)


def test_extra_keys_are_rejected_so_nothing_silently_passes():
    with pytest.raises(Exception):
        validate_trigger_config(
            config_with_scan(
                {
                    "object_type": "member",
                    "named_query": "health_score_dropped",
                    "params": {"points": 15},
                    "dedupe_window_days": 5,
                    "extra": True,
                }
            ),
            NamedQueryRegistry.default(),
        )
