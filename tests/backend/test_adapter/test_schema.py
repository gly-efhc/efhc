from __future__ import annotations
import asyncio
import pytest
from demo_backend.schema import inspect_schema, check_user, assert_completed_genesis, REQUIRED_TABLES, REQUIRED_VIEWS


class Result:
    def __init__(self, entries):
        self._entries = entries
    def mappings(self):
        return self
    def all(self):
        return self._entries
    def one(self):
        return self._entries[0]
    def scalar_one_or_none(self):
        return self._entries[0] if self._entries else None


class FakeDb:
    def __init__(self, entries):
        self.entries = entries
    async def execute(self, stmt, params=None):
        return Result(self.entries)


def test_reports_actual_existing_tables_without_ddl():
    entries = [{"table_schema": s,"table_name": n,"table_type":"BASE TABLE"}
               for s, names in REQUIRED_TABLES.items() for n in names]
    entries += [{"table_schema":"efhc_demo_public","table_name":v,"table_type":"VIEW"} for v in REQUIRED_VIEWS]
    obj = asyncio.run(inspect_schema(FakeDb(entries)))
    assert obj["ok"] and not obj["missing"]
    assert obj["physical_tables"] == len(entries) - len(REQUIRED_VIEWS)
    assert obj["views"] == len(REQUIRED_VIEWS)


def test_requires_real_existing_user_id():
    assert not asyncio.run(check_user(FakeDb([]), "88"))
    assert asyncio.run(check_user(FakeDb([1]), "0000000088"))


def genesis_row(**overrides):
    return {
        "project_id": "fragrant-mountain-35143707",
        "branch_id": "br-winter-rice-zalqeb10",
        "database_name": "neondb",
        "marker": "COMPLETE",
        "users": 16000,
        "referrals": 12000,
        "activated": 10000,
        "ranked": 16000,
        "panels": 36999,
        "reserved_identity_records": 0,
        "bank": "4000000.00000000",
        "user_balances": "1000000.00000000",
        **overrides,
    }


@pytest.mark.parametrize("overrides", [
    {},
    {"users": 16002, "panels": 37011},
    {"users": 16003, "referrals": 12001, "activated": 10001,
     "ranked": 16001, "panels": 37012},
])
def test_completed_genesis_accepts_canonical_growth(overrides):
    asyncio.run(assert_completed_genesis(FakeDb([genesis_row(**overrides)])))


@pytest.mark.parametrize("key,value", [
    ("users", 15999), ("referrals", 11999), ("activated", 9999),
    ("ranked", 15999), ("panels", 36998),
    ("project_id", "wrong-project"), ("branch_id", "wrong-branch"),
    ("database_name", "wrong-db"), ("marker", "INCOMPLETE"),
    ("reserved_identity_records", 1),
])
def test_completed_genesis_rejects_seed_loss_or_identity_drift(key, value):
    with pytest.raises(RuntimeError, match="GENESIS_TEST_STARTUP_INVARIANT:" + key):
        asyncio.run(assert_completed_genesis(FakeDb([genesis_row(**{key: value})])))


def test_completed_genesis_rejects_supply_drift_after_growth():
    row = genesis_row(users=16002, bank="4000000.00000001")
    with pytest.raises(RuntimeError, match="GENESIS_TEST_STARTUP_BANK_SUPPLY_MISMATCH"):
        asyncio.run(assert_completed_genesis(FakeDb([row])))
