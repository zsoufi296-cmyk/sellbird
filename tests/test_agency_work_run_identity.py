"""Strict client work-run identity validation regression tests."""

import pytest

from sellbird.agency_acquisition import _strict_work_run_id


@pytest.mark.parametrize("value, expected", [
    (None, ""),
    ("", ""),
    ("run_123-abc", "run_123-abc"),
    ("x" * 64, "x" * 64),
])
def test_work_run_id_accepts_only_exact_valid_identity(value, expected):
    assert _strict_work_run_id(value) == expected


@pytest.mark.parametrize("value", [
    123,
    True,
    [],
    {},
    " run_123",
    "run_123 ",
    "x" * 65,
    "run/123",
    "run\\n123",
])
def test_work_run_id_rejects_coercion_whitespace_and_truncation(value):
    with pytest.raises(ValueError):
        _strict_work_run_id(value)


def test_work_run_id_can_be_required():
    with pytest.raises(ValueError, match="required"):
        _strict_work_run_id("", required=True)
