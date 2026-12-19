"""Discovery spend-cap validation tests."""

import pytest

from sellbird.dashboard import _parse_discovery_spend_cap


def test_explicit_zero_budget_is_preserved():
    assert _parse_discovery_spend_cap(0) == 0.0
    assert _parse_discovery_spend_cap("0.00") == 0.0


def test_missing_budget_defaults_to_zero_spend():
    assert _parse_discovery_spend_cap(None) == 0.0


def test_discovery_library_entrypoints_default_to_zero_spend():
    from inspect import signature
    from sellbird.collectors.discover import run_discovery
    from sellbird.pipeline import run_prospecting

    assert signature(run_discovery).parameters["max_spend"].default == 0.0
    assert signature(run_prospecting).parameters["max_spend"].default == 0.0


@pytest.mark.parametrize("value", [-1, "-0.01", "NaN", "Infinity", "not-a-number", True, False])
def test_invalid_discovery_budget_is_rejected(value):
    with pytest.raises(ValueError):
        _parse_discovery_spend_cap(value)
