"""Regression tests for tenant-scoped research contact counts."""

import pytest

from sellbird.agency_acquisition import _research_contact_count


class _Cursor:
    async def fetchone(self):
        return (7,)


class _DB:
    def __init__(self):
        self.queries = []

    async def execute(self, query, params):
        self.queries.append((query, params))
        return _Cursor()


@pytest.mark.asyncio
async def test_work_run_research_does_not_read_company_global_contacts():
    db = _DB()
    count = await _research_contact_count(
        db, work_run_scoped=True, company_id="company-a"
    )
    assert count == 0
    assert db.queries == []


@pytest.mark.asyncio
async def test_unscoped_company_research_can_read_legacy_contact_count():
    db = _DB()
    count = await _research_contact_count(
        db, work_run_scoped=False, company_id="company-a"
    )
    assert count == 7
    assert len(db.queries) == 1
    assert db.queries[0][1] == ("company-a",)
