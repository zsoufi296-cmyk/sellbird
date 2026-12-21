"""Strict client work-run identity validation regression tests."""

import pytest

from sellbird.agency_acquisition import _strict_work_run_id, _work_run_filter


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



def test_work_run_sql_filter_preserves_exact_identity():
    clause, params = _work_run_filter("run_123-abc")
    assert clause == " AND work_run_id=?"
    assert params == ["run_123-abc"]


@pytest.mark.parametrize("value", ["x" * 65, " run_123", "run/123", 123])
def test_work_run_sql_filter_never_silently_normalizes_identity(value):
    with pytest.raises(ValueError):
        _work_run_filter(value)
