(
    'Local financial replay of the central collection feed in the '
    'existing scheduler.\n\nCollect only NFTs touching a recorded '
    'eligible binding; never scan per\nuser. A positive cursor is not '
    'a complete collection absence watermark.\nCurrent account VIP is '
    'resolved only by the local registry reconciliation.\nThis pass '
    'materializes the confirmed account-status timeline for finance.\n'
)

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from app.core.config_core import get_settings
from app.crud import scheduler_maintenance_crud as progress_crud
from app.crud import vip_registry_crud as crud
from app.domain.finance.ton_assets import TON_MAINNET
from app.domain.temporal_energy import Interval
from sqlalchemy.ext.asyncio import AsyncSession

POSITIVE_PROGRESS_KEY = "scheduler.vip_collection.positive_periods"
BOOTSTRAP_KEY = "scheduler.vip_binding_history.bootstrap"
OBSERVATION_KEY = "scheduler.vip_collection.observation"
MAX_WINDOW = timedelta(hours=6)


async def qualify_positive_periods(db: AsyncSession) -> dict[str, Any]:
    settings = get_settings()
    if settings.TON_NETWORK != TON_MAINNET:
        raise RuntimeError("VIP qualification requires TON mainnet")
    bootstrap = (
        await progress_crud.read_ton_provider_progress(
            db, BOOTSTRAP_KEY
        )
    ).scalar_one_or_none()
    raw = (
        await progress_crud.read_ton_provider_progress(
            db, POSITIVE_PROGRESS_KEY
        )
    ).scalar_one_or_none()
    observed = (
        await progress_crud.read_ton_provider_progress(
            db, OBSERVATION_KEY
        )
    ).scalar_one_or_none()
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
    if observation.get("event_feed_checked") is not True:
        return {
            "status": "awaiting_checked_collection_feed",
            "periods_changed": 0,
        }
    observed_through = datetime.fromtimestamp(
        observation["observed_through"], UTC
    )
    cutoff = min(
        observed_through,
        datetime.now(UTC) - timedelta(seconds=15),
        start + MAX_WINDOW,
    )
    if cutoff <= start:
        return {
            "status": "awaiting_finalized_window",
            "periods_changed": 0,
        }
    if not await crud.try_collection_lock(db):
        return {"status": "busy", "periods_changed": 0}
    # Exclusive only during DB finalization, never during provider I/O.
    # Shared binding writers hold their gate until commit. If any event
    # is
    # in flight, retry the window instead of advancing beyond it.
    if not await crud.try_binding_history_finalization_lock(db):
        return {"status": "binding_history_busy", "periods_changed": 0}
    current = (
        await progress_crud.read_ton_provider_progress(
            db, POSITIVE_PROGRESS_KEY
        )
    ).scalar_one_or_none()
    current_observation = (
        await progress_crud.read_ton_provider_progress(
            db, OBSERVATION_KEY
        )
    ).scalar_one_or_none()
    if current != raw or current_observation != observed:
        return {"status": "replay_required", "periods_changed": 0}
    # Both cursors and binding history are stable under their
    # transaction
    # gates. All ownership evidence is already in the central registry.
    count, ownership = await crud.read_collection_event_window(
        db,
        start=start,
        end=cutoff,
        observed_through=observed_through,
    )
    window = Interval(start, cutoff)
    changed = await crud.persist_verified_vip_window(
        db, window=window, ownership=ownership
    )
    raw_ids = str(
        getattr(settings, "TEMPORAL_ENROLL_GLOBAL_IDS", "") or ""
    )
    ids = {
        int(value.strip())
        for value in raw_ids.split(",")
        if value.strip()
    }
    if len(ids) > 100 or any(
        gid <= 0 or gid > 9999999999 for gid in ids
    ):
        raise ValueError("invalid temporal enrollment allowlist")
    enrolled = await crud.enroll_qualified_temporal_owners(
        db,
        allowed_ids=ids,
        window=window,
        ownership=ownership,
    )
    # Explicit rollout gate, default disabled. No separate scheduler or
    # per-owner provider calls. Existing transaction owns the collection
    # lock.
    base_enrolled = await crud.enroll_base_temporal_batch(
        db,
        batch_size=int(
            getattr(settings, "TEMPORAL_BASE_ENROLL_BATCH_SIZE", 0)
        ),
    )
    # Current VIP has already been reconciled from the local registry by
    # the observation pass (or wallet transaction). Historical evidence
    # can
    # arrive later and must never overwrite current cached status.
    next_raw = json.dumps(
        {
            "kind": "positive_periods_only",
            "processed_until": window.end.isoformat(),
            "items": count,
        },
        sort_keys=True,
    )
    if not await progress_crud.compare_set_ton_provider_progress(
        db,
        POSITIVE_PROGRESS_KEY,
        raw,
        next_raw,
    ):
        raise RuntimeError("VIP positive progress conflict")
    return {
        "status": "positive_periods_persisted"
        if count
        else "no_positive_candidate",
        "periods_changed": changed,
        "status_changed": 0,
        "enrolled": enrolled,
        "base_enrolled": base_enrolled,
        "items": count,
        "processed_until": window.end.isoformat(),
        "complete_collection_coverage": False,
    }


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


async def wallet_in_current_vip_registry(
    db: AsyncSession, *, wallet_address: str
) -> bool:
    """Read-only API service; no provider request."""
    return await crud.wallet_in_current_vip_registry(
        db, wallet_address=wallet_address
    )
