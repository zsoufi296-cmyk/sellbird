"""Regression tests for strict discovery work-run ID parsing."""

import pytest

from sellbird.dashboard import _parse_discovery_work_run_id


@pytest.mark.parametrize("value, expected", [
    (None, ""),
    ("", ""),
    ("a" * 32, "a" * 32),
    ("A_-" * 21 + "A", "A_-" * 21 + "A"),
    ("x" * 64, "x" * 64),
])
def test_valid_discovery_work_run_ids_are_preserved(value, expected):
    assert _parse_discovery_work_run_id(value) == expected


@pytest.mark.parametrize("value", [
    123,
    True,
    [],
    {},
    " " + "a" * 32,
    "a" * 32 + " ",
    "x" * 65,
    "bad/id",
    "bad\\nid",
])
def test_invalid_discovery_work_run_ids_are_rejected(value):
    with pytest.raises(ValueError):
        _parse_discovery_work_run_id(value)
