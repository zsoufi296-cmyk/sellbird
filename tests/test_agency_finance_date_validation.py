"""Strict invoice date input validation regression tests."""

import pytest

from sellbird.agency_finance import _date


@pytest.mark.parametrize("value, expected", [
    (None, ""),
    ("", ""),
    ("2026-12-21", "2026-12-21"),
])
def test_invoice_date_accepts_only_canonical_iso_strings(value, expected):
    assert _date(value) == expected


@pytest.mark.parametrize("value", [
    20261221,
    True,
    [],
    {},
    "2026-12-21junk",
    "2026-12-21 ",
    " 2026-12-21",
    "2026-2-1",
    "2026-02-30",
])
def test_invoice_date_rejects_coercion_and_malformed_values(value):
    with pytest.raises((ValueError, TypeError)):
        _date(value)
