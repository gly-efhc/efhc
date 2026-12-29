from __future__ import annotations

from bisect import insort
from datetime import UTC, datetime, timedelta
from decimal import ROUND_DOWN, Decimal
from typing import Any

from app.core.logging_core import get_logger
from app.core.system_locks import get_rate_base_d8, get_rate_vip_d8
from app.crud import sync_snapshot_crud as crud
from app.crud.temporal_energy_projection import project_owner_generation
from app.domain.finance.efhc_amounts import (
    EFHC_DECIMALS as EFHC_DECIMALS,
)
from app.domain.finance.efhc_amounts import EFHC_QUANTUM as Q8
from app.domain.temporal_energy import vip_panel_capacity
from app.lib.time import utcnow
from app.schemas.notification_preferences_schemas import (
    NotificationPreferences,
)
from app.schemas.sync_api_schemas import (
    ExchangePart,
    GenerationContinuation,
    PanelsPart,
    ProfilePart,
    SyncMeta,
    SyncSnapshotOut,
)
from app.services.energy_service import (
    generate_energy_for_user as svc_generate_for_user,
)
from app.services.exchange_service import (
    preview_exchange as svc_preview_exchange,
)
from app.services.panels_service import (
    panels_summary as svc_panels_summary,
)
from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)

GEN_PER_SEC_BASE_KWH = get_rate_base_d8()
GEN_PER_SEC_VIP_KWH = get_rate_vip_d8()

TICK_SECONDS = 600  # плановый ритм планировщика 10 минут


def d8(x: Any) -> Decimal:
    """Привести Decimal к d8 с округлением вниз."""
    return Decimal(str(x)).quantize(Q8, rounding=ROUND_DOWN)


def _active_panel_continuation(
    panels: tuple[dict, ...],
    boundary_us: int,
    capacity: int,
) -> list[dict]:
    (
        'The server owns queue order; only already known expiry can '
        'promote offline.\n\n    App display never anticipates a new '
        'NFT, transfer or activation. The\n    snapshot query orders '
        'by activation/Panel ID. The Kth latest preceding\n    expiry '
        'is exactly when this panel enters the first K remaining '
        'panels.\n    '
    )
    expiries: list[int] = []
    result = []
    for panel in panels:
        expiry = int(panel["expires_at_us"])
        vip_from = None
        if capacity:
            start = (
                max(boundary_us, expiries[-capacity])
                if len(expiries) >= capacity
                else boundary_us
            )
            if start < expiry:
                vip_from = str(start)
        result.append({**panel, "vip_from_us": vip_from})
        insort(expiries, expiry)
    return result


class SyncSnapshotError(Exception):
    def __init__(self, *, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


async def _enqueue_resync_energy(
    db: AsyncSession, *, global_id: int, reason: str, minutes: int = 10
) -> int:
    rid = await crud.enqueue_resync(
        db, global_id=global_id, reason=reason, minutes=minutes
    )
    await db.commit()
    return int(rid[0]) if rid else 0


def _is_transient_error(e: Exception) -> bool:
    """Определяет временную (транзиентную) ошибку."""
    s = f"{type(e).__name__}: {e}".lower()
    signs = (
        "timeout",
        "temporar",
        "connection",
        "too many",
        "locked",
        "deadlock",
        "network",
        "server error",
    )
    return any(sign in s for sign in signs)


def _calc_next_tick_eta_sec(server_now_epoch: int) -> int:
    """
    Считает, сколько секунд до ближайшего «кратного 600» момента.
    Например, если TICK_SECONDS=600, то тики: 00:00, 00:10, 00:20, ...
    """
    r = server_now_epoch % TICK_SECONDS
    return 0 if r == 0 else (TICK_SECONDS - r)


# ----------------------------------------------------------------------
# POST /sync/me?fresh=1 — «жёсткая» сверка снапшота для UI
# ----------------------------------------------------------------------


async def build_snapshot(
    db: AsyncSession, *, global_id: int, fresh: bool
) -> SyncSnapshotOut:
    fallback_task_id: int | None = None
    generation_checkpoint_iso: str | None = None
    record = await crud.read_profile(db, global_id=global_id)
    if not record:
        raise SyncSnapshotError(
            status_code=404,
            detail="user_not_found",
        )

    temporal = len(record) > 8 and bool(record[8])
    if fresh and not temporal:
        try:
            generation_result = await svc_generate_for_user(
                db, global_id=int(global_id)
            )
            generation_checkpoint_iso = generation_result.get(
                "checkpoint_at"
            )
        except Exception as exc:
            logger.warning(
                "sync: generate_for_user failed global_id=%s: %s",
                global_id,
                exc,
            )
            if _is_transient_error(exc):
                try:
                    reason = f"transient: {type(exc).__name__}: {exc}"
                    fallback_task_id = await _enqueue_resync_energy(
                        db,
                        global_id=int(global_id),
                        reason=reason,
                        minutes=10,
                    )
                except Exception as enqueue_error:
                    logger.warning(
                        "sync: enqueue resync failed: %s",
                        enqueue_error,
                    )

    if fresh and not temporal:
        record = await crud.read_profile(db, global_id=global_id)
        if not record:
            raise SyncSnapshotError(
                status_code=404, detail="user_not_found"
            )
        temporal = len(record) > 8 and bool(record[8])
    projection = None
    if temporal:
        boundary = utcnow()
        projection = (
            await project_owner_generation(
                db,
                global_ids=[int(global_id)],
                as_of=boundary,
                include_active_panels=True,
            )
        )[int(global_id)]
        generation_checkpoint_iso = boundary.isoformat()

    is_vip = bool(record[1])
    has_activ = bool(record[2])
    profile = ProfilePart(
        global_id=f"{int(record[7]):010d}",
        username=record[0],
        is_vip=is_vip,
        has_activ=has_activ,
        main_balance=str(d8(record[3])),
        bonus_balance=str(d8(record[4])),
        available_kwh=str(
            d8(projection.available_kwh if projection else record[5])
        ),
        total_generated_kwh=str(
            d8(
                projection.total_generated_kwh
                if projection
                else record[6]
            )
        ),
        gen_per_sec_base=str(GEN_PER_SEC_BASE_KWH),
        gen_per_sec_vip=str(GEN_PER_SEC_VIP_KWH),
    )

    if projection is not None:
        active_count = len(projection.active_panel_projection)
        expiry_us = min(
            (
                int(p["expires_at_us"])
                for p in projection.active_panel_projection
            ),
            default=None,
        )
        nearest = (
            datetime(1970, 1, 1, tzinfo=UTC)
            + timedelta(microseconds=expiry_us)
            if expiry_us is not None
            else None
        )
    else:
        panel_summary = await svc_panels_summary(
            db, global_id=int(global_id)
        )
        active_count = int(panel_summary.active_count)
        nearest = panel_summary.nearest_expire_at
    capacity = (
        vip_panel_capacity(projection.current_nft_count)
        if projection is not None
        and projection.current_nft_count is not None
        else active_count
        if is_vip
        else 0
    )
    vip_count = min(active_count, capacity)
    gen_per_sec_effective = d8(
        Decimal(active_count - vip_count) * GEN_PER_SEC_BASE_KWH
        + Decimal(vip_count) * GEN_PER_SEC_VIP_KWH
    )
    panels = PanelsPart(
        active_count=active_count,
        total_generated_by_panels=str(
            d8(
                projection.total_generated_kwh
                if projection
                else panel_summary.total_generated_by_panels
            )
        ),
        nearest_expire_at=(nearest.isoformat() if nearest else None),
    )

    if projection:
        exchange_preview = ExchangePart(
            ok=True,
            available_kwh=str(d8(projection.available_kwh)),
            max_exchangeable_kwh=str(d8(projection.available_kwh)),
            rate_kwh_to_efhc=str(d8(1)),
            detail="",
        )
    else:
        exchange = await svc_preview_exchange(
            db, global_id=int(global_id)
        )
        exchange_preview = ExchangePart(
            ok=bool(exchange.ok),
            available_kwh=str(d8(exchange.available_kwh)),
            max_exchangeable_kwh=str(d8(exchange.max_exchangeable_kwh)),
            rate_kwh_to_efhc=str(d8(exchange.rate_kwh_to_efhc)),
            detail=exchange.detail,
        )

    if projection is not None:
        now_timestamp = boundary
        epoch_value = int(boundary.timestamp())
    else:
        now_pair = await crud.read_db_now(db)
        if now_pair is None:
            raise SyncSnapshotError(
                status_code=500, detail="db_now_failed"
            )
        epoch_value, now_timestamp = now_pair
    meta = SyncMeta(
        server_now_iso=str(now_timestamp.isoformat()),
        generation_checkpoint_at_iso=generation_checkpoint_iso,
        gen_per_sec_effective=str(gen_per_sec_effective),
        next_scheduler_eta_sec=int(
            _calc_next_tick_eta_sec(int(epoch_value))
        ),
        fallback_task_id=fallback_task_id,
    )
    continuation = None
    if projection is not None:
        elapsed = boundary - datetime(1970, 1, 1, tzinfo=UTC)
        boundary_us = (
            elapsed.days * 86400 + elapsed.seconds
        ) * 1000000 + elapsed.microseconds
        continuation = GenerationContinuation.model_validate(
            {
                "as_of_us": str(boundary_us),
                "exchanged_kwh_total": str(
                    d8(projection.exchanged_kwh_total)
                ),
                "active_panels": _active_panel_continuation(
                    projection.active_panel_projection,
                    boundary_us,
                    capacity,
                ),
            }
        )
    output = SyncSnapshotOut(
        profile=profile,
        panels=panels,
        exchange_preview=exchange_preview,
        meta=meta,
        generation_continuation=continuation,
        notification_preferences=(
            NotificationPreferences(
                enabled=bool(record[9])
                if record[9] is not None
                else True,
                language=record[10],
                revision=int(record[11] or 0),
            )
            if len(record) > 11
            else None
        ),
    )

    return output
