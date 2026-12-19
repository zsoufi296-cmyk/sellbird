"""Discovery spend-cap validation tests."""

import pytest

from sellbird.dashboard import _parse_discovery_spend_cap


def test_explicit_zero_budget_is_preserved():
    assert _parse_discovery_spend_cap(0) == 0.0
    assert _parse_discovery_spend_cap("0.00") == 0.0


def test_missing_budget_defaults_to_zero_spend():
    assert _parse_discovery_spend_cap(None) == 0.0


@pytest.mark.parametrize("value", [-1, "-0.01", "NaN", "Infinity", "not-a-number"])
def test_invalid_discovery_budget_is_rejected(value):
    with pytest.raises(ValueError):
        _parse_discovery_spend_cap(value)
