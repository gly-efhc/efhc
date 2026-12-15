"""Isolated PostgreSQL evidence/cursor atomicity and restart replay."""
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from app.integrations.vip_collection_api import SnapshotItem, Transfer
from app.services import vip_collection_monitor as monitor

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_collection_observation_is_idempotent_and_not_financial(
    db_clean, integration_session_factory, monkeypatch,
):
    factory = integration_session_factory
    monkeypatch.setattr(monitor, "get_settings", lambda: SimpleNamespace(
        TON_NETWORK="mainnet", TONCENTER_API_KEY="",
    ))
    item = "0:" + "1" * 64
    old = "0:" + "a" * 64
    new = "0:" + "b" * 64
    t = datetime.now(UTC).replace(microsecond=0)
    snapshot = (SnapshotItem(item, 0, new, new, False, 100),)
    events = (Transfer(item, old, new, 100, "c" * 64, t),)

    async def source(**kwargs):
        return snapshot, events

    monkeypatch.setattr(monitor, "read_collection", source)
    async with factory() as db:
        first = await monitor.observe_collection(db)
        await db.commit()
    assert first["new_transfers"] == 1
    assert not first["financial_coverage"]
    async with factory() as db:
        second = await monitor.observe_collection(db)
        await db.commit()
    assert second["new_transfers"] == 0
    async with factory() as db:
        counts = (await db.execute(text(
            "SELECT count(*) FILTER (WHERE source='snapshot' AND superseded_at IS NULL), "
            "count(*) FILTER (WHERE source='transfer') FROM efhc_core.vip_nft_owners"
        ))).one()
        assert tuple(counts) == (1, 1)
        assert (await db.execute(text(
            "SELECT count(*) FROM efhc_core.vip_periods"
        ))).scalar_one() == 0

    async def unavailable(**kwargs):
        raise ValueError("incomplete provider response")

    monkeypatch.setattr(monitor, "read_collection", unavailable)
    async with factory() as db:
        with pytest.raises(ValueError):
            await monitor.observe_collection(db)
        await db.rollback()
    async with factory() as db:
        assert (await db.execute(text(
            "SELECT count(*) FROM efhc_core.vip_nft_owners"
        ))).scalar_one() == 2
