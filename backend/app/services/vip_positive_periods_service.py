"""One positive ownership qualification pass in the existing scheduler.

Collect only NFTs touching a recorded eligible binding; never scan per
user. A positive cursor is not a complete collection absence watermark.
Current account VIP is resolved only by the local registry reconciliation.
This pass materializes the confirmed account-status timeline for finance.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config_core import get_settings
from app.crud import scheduler_maintenance_crud as progress_crud
from app.crud import vip_registry_crud as crud
from app.domain.finance.ton_assets import TON_MAINNET
from app.domain.temporal_energy import Interval
from app.integrations.vip_collection_api import SnapshotItem, Transfer
from app.integrations.vip_ownership_window import qualify_collection_window

POSITIVE_PROGRESS_KEY = "scheduler.vip_collection.positive_periods"
BOOTSTRAP_KEY = "scheduler.vip_binding_history.bootstrap"
OBSERVATION_KEY = "scheduler.vip_collection.observation"
MAX_WINDOW = timedelta(hours=6)


async def qualify_positive_periods(db: AsyncSession) -> dict[str, Any]:
    settings = get_settings()
    if settings.TON_NETWORK != TON_MAINNET:
        raise RuntimeError("VIP qualification requires TON mainnet")
    bootstrap = (await progress_crud.read_ton_provider_progress(db, BOOTSTRAP_KEY)).scalar_one_or_none()
    raw = (await progress_crud.read_ton_provider_progress(db, POSITIVE_PROGRESS_KEY)).scalar_one_or_none()
    observed = (await progress_crud.read_ton_provider_progress(db, OBSERVATION_KEY)).scalar_one_or_none()
    if bootstrap is None or observed is None:
        return {"status": "awaiting_observation", "periods_changed": 0}
    marker = json.loads(bootstrap)
    if marker.get("kind") != "prospective_binding_history":
        raise ValueError("invalid VIP binding bootstrap")
    start = datetime.fromisoformat(marker["completed_at"])
    if raw is not None:
        state = json.loads(raw)
        if state.get("kind") != "positive_periods_only":
            raise ValueError("invalid VIP positive progress")
        start = datetime.fromisoformat(state["processed_until"])
    observation = json.loads(observed)
    if observation.get("kind") != "observation_only":
        raise ValueError("invalid VIP observation")
    cutoff = min(datetime.fromtimestamp(observation["observed_through"], UTC),
                 datetime.now(UTC) - timedelta(seconds=15), start + MAX_WINDOW)
    if cutoff <= start:
        return {"status": "awaiting_finalized_window", "periods_changed": 0}
    items, events = await crud.relevant_nft_window(db, start=start, end=cutoff)
    # Copy plain evidence before rollback; no network I/O under DB locks.
    candidates = tuple(SnapshotItem(*item) for item in items)
    transfers = tuple(Transfer(*event) for event in events)
    await db.rollback()
    if candidates:
        window, ownership = await qualify_collection_window(
            api_key=settings.TONCENTER_API_KEY, start=start, cutoff=cutoff,
            items=candidates, events=transfers,
        )
    else:
        # Advance only the observation-selection cursor. This is explicitly
        # not financial coverage, and prevents permanent starvation of future
        # acquisitions when no user owns an NFT for more than MAX_WINDOW.
        window, ownership = Interval(start, cutoff), ()
    if not await crud.try_collection_lock(db):
        return {"status": "busy", "periods_changed": 0}
    # Exclusive only during DB finalization, never during provider I/O.
    # Shared binding writers hold their gate until commit. If any event is
    # in flight, retry the window instead of advancing beyond it.
    if not await crud.try_binding_history_finalization_lock(db):
        return {"status": "binding_history_busy", "periods_changed": 0}
    current = (await progress_crud.read_ton_provider_progress(db, POSITIVE_PROGRESS_KEY)).scalar_one_or_none()
    current_observation = (await progress_crud.read_ton_provider_progress(db, OBSERVATION_KEY)).scalar_one_or_none()
    if current != raw or current_observation != observed:
        return {"status": "replay_required", "periods_changed": 0}
    # Recheck selection after external proof I/O. A concurrently committed
    # eligible binding may have an event time inside the selected window.
    # Never advance the cursor past a newly relevant item or transfer.
    current_items, current_events = await crud.relevant_nft_window(db, start=start, end=cutoff)
    if current_items != items or current_events != events:
        return {"status": "replay_required", "periods_changed": 0}
    changed = await crud.persist_verified_vip_window(db, window=window, ownership=ownership)
    raw_ids = str(getattr(settings, "TEMPORAL_ENROLL_GLOBAL_IDS", "") or "")
    ids = {int(value.strip()) for value in raw_ids.split(",") if value.strip()}
    if len(ids)>100 or any(gid<=0 or gid>9999999999 for gid in ids):
        raise ValueError("invalid temporal enrollment allowlist")
    enrolled = await crud.enroll_qualified_temporal_owners(
        db, allowed_ids=ids, window=window, ownership=ownership,
    )
    # Explicit rollout gate, default disabled. No separate scheduler or
    # per-owner provider calls. Existing transaction owns the collection lock.
    base_enrolled = await crud.enroll_base_temporal_batch(
        db, batch_size=int(getattr(settings, "TEMPORAL_BASE_ENROLL_BATCH_SIZE", 0)),
    )
    # Current VIP has already been reconciled from the local registry by
    # the observation pass (or wallet transaction). Historical evidence can
    # arrive later and must never overwrite current cached status.
    next_raw = json.dumps({"kind": "positive_periods_only",
                           "processed_until": window.end.isoformat(),
                           "items": len(candidates)}, sort_keys=True)
    if not await progress_crud.compare_set_ton_provider_progress(
        db, POSITIVE_PROGRESS_KEY, raw, next_raw,
    ):
        raise RuntimeError("VIP positive progress conflict")
    return {"status": "positive_periods_persisted" if candidates else "no_positive_candidate",
            "periods_changed": changed, "status_changed": 0, "enrolled": enrolled,
            "base_enrolled": base_enrolled, "items": len(candidates),
            "processed_until": window.end.isoformat(),
            "complete_collection_coverage": False}


async def run_once() -> dict[str, Any]:
    from app.core.database_core import db_session

    async with db_session() as db:
        try:
            result = await qualify_positive_periods(db)
            await db.commit()
            return result
        except BaseException:
            await db.rollback()
            raise
