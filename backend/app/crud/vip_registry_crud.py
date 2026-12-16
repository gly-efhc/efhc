"""Collection evidence persistence. Callers own transaction boundaries."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.temporal_energy import Interval, WalletPeriod, verified_vip_intervals
from app.models.vip_registry_models import VipNftOwner, VipPeriod, VipWalletBindingHistory
from app.models.wallets_models import WalletBinding


async def try_collection_lock(db: AsyncSession) -> bool:
    result = await db.execute(text(
        "SELECT pg_try_advisory_xact_lock(hashtextextended('efhc.vip.collection', 0))"
    ))
    return bool(result.scalar_one())


async def lock_binding_history_write(db: AsyncSession) -> None:
    """Shared transaction gate: history events may commit concurrently."""
    await db.execute(text(
        "SELECT pg_advisory_xact_lock_shared(hashtextextended('efhc.vip.binding.history', 0))"
    ))


async def try_binding_history_finalization_lock(db: AsyncSession) -> bool:
    """Do not advance a financial cursor past an in-flight binding event."""
    result = await db.execute(text(
        "SELECT pg_try_advisory_xact_lock(hashtextextended('efhc.vip.binding.history', 0))"
    ))
    return bool(result.scalar_one())


async def current_rows(db: AsyncSession) -> dict[str, VipNftOwner]:
    result = await db.execute(select(VipNftOwner).where(
        VipNftOwner.source == "snapshot", VipNftOwner.superseded_at.is_(None),
    ))
    return {row.nft_address: row for row in result.scalars()}


async def transfer_rows(
    db: AsyncSession, *, from_time: datetime,
) -> dict[tuple[str, int], VipNftOwner]:
    result = await db.execute(select(VipNftOwner).where(
        VipNftOwner.source == "transfer", VipNftOwner.effective_at >= from_time,
    ))
    return {(row.nft_address, int(row.tx_lt)): row for row in result.scalars()}


async def supersede(db: AsyncSession, ids: list[int], observed_at: datetime) -> None:
    if ids:
        await db.execute(update(VipNftOwner).where(
            VipNftOwner.id.in_(ids), VipNftOwner.superseded_at.is_(None),
        ).values(superseded_at=observed_at))


async def stage_evidence(db: AsyncSession, rows: list[dict[str, Any]]) -> None:
    if rows:
        # Do not ignore uniqueness conflicts: a divergent replay must roll
        # back rather than advance observation progress.
        await db.execute(insert(VipNftOwner.__table__), rows)


async def wallet_in_current_vip_registry(db: AsyncSession, *, wallet_address: str) -> bool:
    """Read-only indexed membership; never contacts the provider."""
    result = await db.execute(text("""
        SELECT EXISTS (
            SELECT 1 FROM efhc_core.vip_nft_owners
            WHERE wallet_address=:wallet AND source='snapshot'
              AND superseded_at IS NULL
        )
    """), {"wallet":wallet_address})
    return bool(result.scalar_one())


async def current_direct_vip_global_ids(db: AsyncSession) -> set[int]:
    """Current observed candidates only; not proof of temporal coverage.

    OWNER: marketplace custody ends eligibility. Never join reported
    beneficial ownership or use a sale label as a substitute for owner_address.
    """
    result = await db.execute(
        select(WalletBinding.global_id)
        .select_from(VipNftOwner)
        .join(WalletBinding, WalletBinding.wallet_address == VipNftOwner.wallet_address)
        .where(
            VipNftOwner.source == "snapshot",
            VipNftOwner.superseded_at.is_(None),
            WalletBinding.is_active.is_(True),
            WalletBinding.proof_verified.is_(True),
        )
        .distinct()
    )
    return {int(global_id) for global_id in result.scalars()}


async def capture_verified_binding(
    db: AsyncSession, *, global_id: int, wallet_id: int,
) -> bool:
    """Record a prospective verified binding in its existing transaction.

    Never infer an earlier interval from proof_verified_at or created_at.
    A repeated proof or primary change preserves an existing open interval.
    The binding row lock serializes capture with detach/reactivation.
    """
    wallet = (await db.execute(
        select(WalletBinding.wallet_address)
        .where(
            WalletBinding.id == wallet_id,
            WalletBinding.global_id == global_id,
            WalletBinding.is_active.is_(True),
            WalletBinding.proof_verified.is_(True),
        )
        .with_for_update()
    )).scalar_one_or_none()
    if wallet is None:
        raise ValueError("verified wallet binding required for history capture")
    prior = (await db.execute(
        select(VipWalletBindingHistory.global_id).where(
            VipWalletBindingHistory.wallet_address == wallet,
            VipWalletBindingHistory.eligible_until.is_(None),
        ).with_for_update()
    )).scalar_one_or_none()
    if prior is not None:
        if int(prior) != global_id:
            raise ValueError("open verified wallet history owner conflict")
        return False
    await lock_binding_history_write(db)
    await db.execute(insert(VipWalletBindingHistory.__table__).values(
        global_id=global_id,
        wallet_address=wallet,
        eligible_from=func.clock_timestamp(),
    ))
    return True


async def close_ineligible_bindings(
    db: AsyncSession, *, global_id: int, wallet_address: str | None = None,
) -> None:
    """Close only open intervals whose verified active binding no longer exists.

    Called after a binding mutation, inside the same transaction. A remaining
    verified wallet is not closed; a concurrent new active binding is not
    mistaken for a removed one. The database statement clock gives one
    prospective boundary. No NFT/energy/ledger mutation occurs here.
    """
    history = VipWalletBindingHistory
    still_verified = select(WalletBinding.id).where(
        WalletBinding.global_id == history.global_id,
        WalletBinding.wallet_address == history.wallet_address,
        WalletBinding.is_active.is_(True),
        WalletBinding.proof_verified.is_(True),
    ).correlate(history).exists()
    stmt = update(history).where(
        history.global_id == global_id,
        history.eligible_until.is_(None),
        ~still_verified,
    )
    if wallet_address is not None:
        stmt = stmt.where(history.wallet_address == wallet_address)
    await lock_binding_history_write(db)
    await db.execute(stmt.values(eligible_until=func.statement_timestamp()))


async def bootstrap_verified_bindings(db: AsyncSession) -> int:
    """One-time prospective capture; caller owns marker and transaction.

    Lock active verified bindings before capture. A conflicting open interval
    for a different owner is an integrity error, not something to ignore.
    Never backdate to a historical proof or wallet creation timestamp.
    """
    result = await db.execute(text("""
        WITH locked AS MATERIALIZED (
            SELECT w.global_id, w.wallet_address
              FROM efhc_core.wallet_bindings AS w
             WHERE w.is_active IS TRUE AND w.proof_verified IS TRUE
             ORDER BY w.id FOR UPDATE
        ), added AS (
            INSERT INTO efhc_core.vip_wallet_binding_history
                (global_id, wallet_address, eligible_from)
            SELECT l.global_id, l.wallet_address, clock_timestamp()
              FROM locked AS l
             WHERE NOT EXISTS (
                SELECT 1 FROM efhc_core.vip_wallet_binding_history AS h
                 WHERE h.wallet_address=l.wallet_address
                   AND h.global_id=l.global_id AND h.eligible_until IS NULL
             )
            RETURNING id
        )
        SELECT count(*) FROM added
    """))
    return int(result.scalar_one())


async def persist_verified_vip_window(
    db: AsyncSession, *, window: Interval, ownership: tuple[WalletPeriod, ...],
) -> int:
    """Materialize confirmed Global ID VIP-status history, not a second status resolver.

    The union of ownership/binding intersections is the account status
    timeline. A finite vip_until is the confirmed-through boundary of an
    ongoing interval until an actual detach/transfer proves its end.
    Adjacent evidence extends the same row; overlapping eligible wallets
    never create a second allowance. A scheduler observation timestamp is
    not an event boundary and must not be substituted for one.

    This is NOT a provider verifier. The caller must establish a consistent complete collection event window
    using the central feed and stored snapshot anchors; isolated snapshots
    without event continuity must not call this function. Each
    interval is intersected with actual recorded verified wallet bindings.
    Owner locking serializes writes; append/adjacent extension and exact
    replay are permitted, but late divergent history requires reconciliation.
    No change to account VIP flag, energy, balances or ledger.
    """
    if not ownership:
        return 0
    if any(p.interval.start < window.start or p.interval.end > window.end
           for p in ownership):
        raise ValueError("ownership outside qualified window")
    wallets = {p.wallet for p in ownership}
    history = VipWalletBindingHistory
    matches = (await db.execute(select(history).where(
        history.wallet_address.in_(wallets),
        history.eligible_from < window.end,
        or_(history.eligible_until.is_(None), history.eligible_until > window.start),
    ))).scalars().all()
    owners: dict[int, list[WalletPeriod]] = {}
    for row in matches:
        start = max(window.start, row.eligible_from)
        end = min(window.end, row.eligible_until or window.end)
        if start < end:
            owners.setdefault(int(row.global_id), []).append(
                WalletPeriod(row.wallet_address, Interval(start, end)),
            )
    changed = 0
    for gid, bindings in sorted(owners.items()):
        periods = verified_vip_intervals(ownership, bindings)
        if not periods:
            continue
        held = (await db.execute(text(
            "SELECT COALESCE(meta->>'vip_late_financial_hold','false')='true' "
            "FROM efhc_core.users WHERE global_id=:gid FOR UPDATE NOWAIT"
        ), {"gid": gid})).scalar_one()
        if held:
            # Replay the complete held owner's history only after the
            # exceptional reconciliation has succeeded.
            continue
        latest = (await db.execute(select(VipPeriod).where(
            VipPeriod.global_id == gid,
        ).order_by(VipPeriod.vip_from.desc()).limit(1))).scalar_one_or_none()
        for period in periods:
            if latest is not None and period.start < latest.vip_until:
                # Exact/contained replay is a no-op; never silently rewrite
                # earlier financial history or bridge an unknown interval.
                existing = (await db.execute(select(VipPeriod).where(
                    VipPeriod.global_id == gid,
                    VipPeriod.vip_from <= period.start,
                ).order_by(VipPeriod.vip_from.desc()).limit(1))).scalar_one_or_none()
                if existing is not None and existing.vip_until >= period.end:
                    continue
                raise ValueError("late or overlapping verified VIP period requires reconciliation")
            if latest is not None and period.start == latest.vip_until:
                latest.vip_until = period.end
            else:
                prefix = 0 if latest is None else (
                    int(latest.prefix_us)
                    + (latest.vip_until - latest.vip_from) // timedelta(microseconds=1)
                )
                latest = VipPeriod(
                    global_id=gid, vip_from=period.start,
                    vip_until=period.end, prefix_us=prefix,
                )
                db.add(latest)
            changed += 1
        await db.flush()
    return changed


async def relevant_nft_window(
    db: AsyncSession, *, start: datetime, end: datetime,
) -> tuple[list[tuple], list[tuple]]:
    """Select collection items touching recorded eligible wallets, not users.

    Include current and superseded snapshot owners and both sides of observed
    transfers. Fetch all recorded transfers for selected items up to the
    upper boundary so the exact predecessor chain can verify continuity.
    """
    rows = (await db.execute(text("""
        WITH eligible AS MATERIALIZED (
            SELECT DISTINCT wallet_address
              FROM efhc_core.vip_wallet_binding_history
             WHERE eligible_from < :end
               AND (eligible_until IS NULL OR eligible_until > :start)
        ), touched AS (
            SELECT DISTINCT n.nft_address
              FROM efhc_core.vip_nft_owners n
              JOIN eligible e ON e.wallet_address=n.wallet_address
                                 OR e.wallet_address=n.old_wallet_address
             WHERE (n.source='snapshot'
                    AND (n.superseded_at IS NULL OR n.superseded_at >= :start))
                OR (n.source='transfer' AND n.effective_at >= :start
                    AND n.effective_at <= :end)
        )
        SELECT n.nft_address,n.nft_index,n.wallet_address,n.reported_real_owner,
               n.on_sale,n.tx_lt
          FROM efhc_core.vip_nft_owners n JOIN touched t USING(nft_address)
         WHERE n.source='snapshot' AND n.superseded_at IS NULL
         ORDER BY n.nft_address
    """), {"start": start, "end": end})).all()
    items = [(r[0], int(r[1]), r[2], r[3], bool(r[4]), int(r[5])) for r in rows]
    if not items:
        return [], []
    events = (await db.execute(text("""
        SELECT nft_address,old_wallet_address,wallet_address,tx_lt,tx_hash,effective_at
          FROM efhc_core.vip_nft_owners
         WHERE source='transfer' AND nft_address=ANY(CAST(:items AS text[]))
           AND effective_at >= :lower AND effective_at <= :end
         ORDER BY tx_lt,nft_address
    """), {"items": [r[0] for r in items], "lower": start - timedelta(seconds=60),
            "end": end})).all()
    return items, [(r[0], r[1], r[2], int(r[3]), r[4], r[5]) for r in events]


async def read_collection_event_window(
    db: AsyncSession, *, start: datetime, end: datetime, observed_through: datetime,
) -> tuple[int, tuple[WalletPeriod, ...]]:
    """Replay stored transfers against snapshot anchors, with no provider calls.

    The collection feed is provider-attested, not independent consensus proof.
    A first-seen snapshot supplies no pre-observation ownership by itself;
    a consistent recorded acquisition can establish an earlier boundary.
    All persisted transfers after the selected anchor are replayed, including
    those after end, to check the current owner before clipping the window.
    """
    rows = (await db.execute(text("""
        SELECT n.nft_address,n.wallet_address,n.tx_lt,
               a.wallet_address,a.tx_lt,a.observed_at
          FROM efhc_core.vip_nft_owners n
          JOIN LATERAL (
            SELECT h.wallet_address,h.tx_lt,h.observed_at
              FROM efhc_core.vip_nft_owners h
             WHERE h.nft_address=n.nft_address AND h.source='snapshot'
             ORDER BY (h.observed_at<=:start) DESC,
                      CASE WHEN h.observed_at<=:start THEN h.observed_at END DESC,
                      h.observed_at ASC,h.tx_lt DESC
             LIMIT 1
          ) a ON true
         WHERE n.source='snapshot' AND n.superseded_at IS NULL
         ORDER BY n.nft_address
    """), {"start":start})).all()
    events = (await db.execute(text("""
        SELECT nft_address,old_wallet_address,wallet_address,tx_lt,effective_at
          FROM efhc_core.vip_nft_owners
         WHERE source='transfer' AND effective_at<=:observed
         ORDER BY nft_address,tx_lt
    """), {"observed":observed_through})).all()
    grouped: dict[str, list] = {}
    for event in events:
        grouped.setdefault(event[0], []).append(event)
    periods: list[WalletPeriod] = []
    for item,current,current_lt,owner,anchor_lt,anchor_at in rows:
        item_events = grouped.get(item, [])
        left = max(start, anchor_at)
        prior_time = None
        if anchor_at > start:
            # A new item can first appear in a snapshot after a recovered
            # transfer. Use the earliest recorded acquisition, not the
            # observation time, after checking its chain reaches the anchor.
            # Never infer the old owner's time before that first transfer.
            before_anchor = [event for event in item_events if event[3] <= anchor_lt]
            if before_anchor:
                first = before_anchor[0]
                chain_owner = first[2]
                chain_time = first[4]
                if chain_time > anchor_at:
                    raise ValueError("collection transfer postdates snapshot anchor")
                for _, old, new, _, when in before_anchor[1:]:
                    if old != chain_owner or when < chain_time or when > anchor_at:
                        raise ValueError("incomplete collection ownership event chain")
                    chain_owner, chain_time = new, when
                if chain_owner != owner:
                    raise ValueError("collection event chain does not reach snapshot anchor")
                owner, anchor_lt = first[2], first[3]
                left = max(start, first[4])
                prior_time = first[4]
        for _,old,new,lt,when in item_events:
            if lt <= anchor_lt:
                continue
            if lt > current_lt or old != owner or (prior_time is not None and when < prior_time):
                raise ValueError("incomplete collection ownership event chain")
            right = min(end,when)
            if left < right:
                periods.append(WalletPeriod(owner,Interval(left,right)))
            owner = new
            left = max(left,when)
            prior_time = when
        if owner != current:
            raise ValueError("collection event chain does not reach snapshot")
        if left < end:
            periods.append(WalletPeriod(owner,Interval(left,end)))
    return len(rows),tuple(periods)


async def enroll_qualified_temporal_owners(
    db: AsyncSession, *, allowed_ids: set[int], window: Interval,
    ownership: tuple[WalletPeriod, ...],
) -> int:
    """Explicitly authorized, evidence-gated prospective cutover.

    Caller owns the collection transaction. No provider calls, no energy
    writes, and no historical recalculation. Preserve existing settled
    amounts and flag pre-anchor proven periods for separate reconciliation.
    An empty allowlist never changes an account.
    """
    from datetime import UTC
    from app.crud.temporal_energy_projection import project_owner_generation

    if not allowed_ids:
        return 0
    ending = sorted({p.wallet for p in ownership if p.interval.end == window.end})
    if not ending:
        return 0
    candidates = (await db.execute(text("""
        SELECT u.global_id
          FROM efhc_core.users u
         WHERE u.global_id=ANY(CAST(:ids AS bigint[]))
           AND u.is_active AND NOT u.is_vip
           AND COALESCE(u.meta->>'temporal_energy_enabled','false')<>'true'
           AND EXISTS (
                SELECT 1 FROM efhc_core.wallet_bindings w
                JOIN efhc_core.vip_wallet_binding_history h
                  ON h.global_id=w.global_id AND h.wallet_address=w.wallet_address
                JOIN efhc_core.vip_nft_owners n ON n.wallet_address=w.wallet_address
                JOIN efhc_core.vip_periods v ON v.global_id=w.global_id
                WHERE w.global_id=u.global_id AND w.is_active AND w.proof_verified
                  AND w.wallet_address=ANY(CAST(:wallets AS text[]))
                  AND h.eligible_until IS NULL AND h.eligible_from<:boundary
                  AND n.source='snapshot' AND n.superseded_at IS NULL
                  AND v.vip_from<:boundary AND v.vip_until>=:boundary
           )
         ORDER BY u.global_id FOR UPDATE OF u SKIP LOCKED
    """), {"ids":sorted(allowed_ids),"wallets":ending,"boundary":window.end})).scalars().all()
    enrolled = 0
    for gid in candidates:
        boundary = datetime.now(UTC)
        await project_owner_generation(db, global_ids=[int(gid)], as_of=boundary)
        # Lock the immutable prospective baseline by retaining the existing
        # checkpoint and amount. The first financial settlement materializes
        # these into a per-panel anchor. The legacy paths are fenced off by
        # the owner marker in this same transaction.
        result = await db.execute(text("""
            UPDATE efhc_core.users u
               SET meta=COALESCE(u.meta,'{}'::jsonb) ||
                    jsonb_build_object('temporal_energy_enabled',true,
                        'temporal_cutover_at',CAST(:at AS timestamptz),
                        'temporal_pre_anchor_vip_pending',EXISTS (
                            SELECT 1 FROM efhc_core.panels p
                            JOIN efhc_core.vip_periods v USING(global_id)
                            WHERE p.global_id=u.global_id
                              AND COALESCE(p.meta->>'protectively_voided','false')<>'true'
                              AND (p.is_active OR p.is_archived)
                              AND v.vip_from<LEAST(p.last_generated_at,p.expires_at)
                              AND v.vip_until>p.activated_at
                        )),
                   updated_at=now()
             WHERE u.global_id=:gid
               AND COALESCE(u.meta->>'temporal_energy_enabled','false')<>'true'
            RETURNING global_id
        """), {"gid":int(gid),"at":boundary})
        if result.scalar_one_or_none() is not None:
            enrolled += 1
    return enrolled


async def enroll_base_temporal_batch(db: AsyncSession, *, batch_size: int) -> int:
    """One explicitly enabled, owner-locked prospective base cohort batch.

    Only after a qualified collection pass, under its collection lock.
    Legacy VIP without any active verified binding is not currently eligible.
    Revoke that flag atomically with prospective BASE cutover; keep legacy VIP
    with verified bindings, proven periods and direct NFT candidates excluded.
    No inference about historic ownership; balances/checkpoints stay unchanged.
    """
    from datetime import UTC
    from app.crud.temporal_energy_projection import project_owner_generation

    if batch_size == 0:
        return 0
    if not 1 <= batch_size <= 1000:
        raise ValueError("invalid base temporal batch")
    ids = [int(gid) for gid in (await db.execute(text("""
        SELECT u.global_id FROM efhc_core.users u
        WHERE u.is_active
          AND (NOT u.is_vip OR NOT EXISTS (
              SELECT 1 FROM efhc_core.wallet_bindings w
              WHERE w.global_id=u.global_id AND w.is_active AND w.proof_verified
          ))
          AND COALESCE(u.meta->>'temporal_energy_enabled','false')<>'true'
          AND NOT EXISTS (
              SELECT 1 FROM efhc_core.vip_periods v WHERE v.global_id=u.global_id
          )
          AND NOT EXISTS (
              SELECT 1 FROM efhc_core.wallet_bindings w
              JOIN efhc_core.vip_nft_owners n ON n.wallet_address=w.wallet_address
              WHERE w.global_id=u.global_id AND w.is_active AND w.proof_verified
                AND n.source='snapshot' AND n.superseded_at IS NULL
          )
        ORDER BY u.is_vip DESC, u.global_id LIMIT :lim FOR UPDATE OF u SKIP LOCKED
    """), {"lim":batch_size})).scalars().all()]
    if not ids:
        return 0
    boundary = datetime.now(UTC)
    # All owners in the batch must pass the same exact balance/panel guard.
    # A failed validation rolls the transaction back, never guesses a baseline.
    await project_owner_generation(db, global_ids=ids, as_of=boundary)
    result = await db.execute(text("""
        UPDATE efhc_core.users u
           SET meta=COALESCE(u.meta,'{}'::jsonb) ||
               jsonb_build_object('temporal_energy_enabled',true,
                   'temporal_cutover_at',CAST(:at AS timestamptz),
                   'temporal_pre_anchor_vip_pending',true),
               is_vip=false,
               vip_since=CASE WHEN u.is_vip THEN NULL ELSE u.vip_since END,
               vip_checked_at=CASE WHEN u.is_vip THEN CAST(:at AS timestamptz) ELSE u.vip_checked_at END,
               updated_at=now()
         WHERE u.global_id=ANY(CAST(:ids AS bigint[]))
           AND (NOT u.is_vip OR NOT EXISTS (
               SELECT 1 FROM efhc_core.wallet_bindings w
               WHERE w.global_id=u.global_id AND w.is_active AND w.proof_verified
           ))
           AND COALESCE(u.meta->>'temporal_energy_enabled','false')<>'true'
        RETURNING u.global_id
    """), {"ids":ids,"at":boundary})
    changed = len(result.fetchall())
    if changed != len(ids):
        raise RuntimeError("base temporal enrollment changed under owner lock")
    return changed


async def reconcile_unbound_vip_batch(db: AsyncSession, *, batch_size: int = 1000) -> int:
    """Current VIP requires at least one active verified wallet, independently of TON.

    Local absence is definitive for current eligibility, not historic NFT
    ownership. Legacy owners switch atomically to the protected temporal
    projection; settled amounts and existing intervals are preserved.
    """
    from datetime import UTC
    from app.crud.temporal_energy_projection import project_owner_generation

    if not 1 <= batch_size <= 1000:
        raise ValueError("invalid unbound VIP batch")
    rows = (await db.execute(text("""
        SELECT u.global_id,
               COALESCE(u.meta->>'temporal_energy_enabled','false')='true' AS temporal
        FROM efhc_core.users u
        WHERE u.is_active AND u.is_vip
          AND NOT EXISTS (
              SELECT 1 FROM efhc_core.wallet_bindings w
              WHERE w.global_id=u.global_id AND w.is_active AND w.proof_verified
          )
        ORDER BY u.global_id LIMIT :lim FOR UPDATE OF u SKIP LOCKED
    """), {"lim":batch_size})).all()
    if not rows:
        return 0
    ids = [int(row[0]) for row in rows]
    legacy = [int(row[0]) for row in rows if not row[1]]
    boundary = datetime.now(UTC)
    if legacy:
        await project_owner_generation(db, global_ids=legacy, as_of=boundary)
    result = await db.execute(text("""
        UPDATE efhc_core.users u
           SET is_vip=false, vip_since=NULL, vip_checked_at=:at,
               meta=CASE WHEN COALESCE(u.meta->>'temporal_energy_enabled','false')='true'
                         THEN u.meta
                         ELSE COALESCE(u.meta,'{}'::jsonb) ||
                              jsonb_build_object('temporal_energy_enabled',true,
                                  'temporal_cutover_at',CAST(:at AS timestamptz),
                                  'temporal_pre_anchor_vip_pending',true) END,
               updated_at=now()
         WHERE u.global_id=ANY(CAST(:ids AS bigint[])) AND u.is_active AND u.is_vip
           AND NOT EXISTS (
               SELECT 1 FROM efhc_core.wallet_bindings w
               WHERE w.global_id=u.global_id AND w.is_active AND w.proof_verified
           )
        RETURNING u.global_id
    """), {"ids":ids,"at":boundary})
    return len(result.fetchall())


async def reconcile_registry_vip_status(
    db: AsyncSession, *, global_id: int | None = None, batch_size: int = 1000,
) -> int:
    """Current status from the local collection registry, not financial proof.

    One or more active verified direct-owner wallets is sufficient. A complete
    cached observation is required to infer non-membership for bound owners;
    no eligible binding independently implies false. No provider calls and
    no historical interval or balance writes. Legacy owners changing status
    enter protected temporal accounting in the same transaction.
    """
    from datetime import UTC
    from app.crud.temporal_energy_projection import project_owner_generation

    if not 1 <= batch_size <= 1000:
        raise ValueError("invalid registry VIP batch")
    if global_id is not None:
        await db.execute(text(
            "SELECT global_id FROM efhc_core.users WHERE global_id=:gid FOR UPDATE"
        ), {"gid":global_id})
    rows = (await db.execute(text("""
        WITH direct AS MATERIALIZED (
            SELECT DISTINCT w.global_id
            FROM efhc_core.wallet_bindings w
            JOIN efhc_core.vip_nft_owners n ON n.wallet_address=w.wallet_address
            WHERE w.is_active AND w.proof_verified
              AND n.source='snapshot' AND n.superseded_at IS NULL
              AND (CAST(:gid AS bigint) IS NULL OR w.global_id=:gid)
        ), ready AS (
            SELECT EXISTS (
                SELECT 1 FROM efhc_core.app_settings
                WHERE key='scheduler.vip_collection.observation'
            ) AS available
        )
        SELECT u.global_id, d.global_id IS NOT NULL AS target,
               COALESCE(u.meta->>'temporal_energy_enabled','false')='true' AS temporal
        FROM efhc_core.users u
        LEFT JOIN direct d USING(global_id)
        CROSS JOIN ready r
        WHERE u.is_active
          AND (CAST(:gid AS bigint) IS NULL OR u.global_id=:gid)
          AND (
              (d.global_id IS NOT NULL AND (NOT u.is_vip OR
                  COALESCE(u.meta->>'temporal_energy_enabled','false')<>'true'))
              OR (u.is_vip AND d.global_id IS NULL AND (
                  r.available OR NOT EXISTS (
                      SELECT 1 FROM efhc_core.wallet_bindings w
                      WHERE w.global_id=u.global_id AND w.is_active AND w.proof_verified
                  )
              ))
          )
        ORDER BY u.global_id LIMIT :lim FOR UPDATE OF u SKIP LOCKED
    """), {"gid":global_id,"lim":batch_size})).all()
    if not rows:
        return 0
    ids = [int(row[0]) for row in rows]
    targets = [bool(row[1]) for row in rows]
    legacy = [int(row[0]) for row in rows if not row[2]]
    boundary = datetime.now(UTC)
    if legacy:
        await project_owner_generation(db, global_ids=legacy, as_of=boundary)
    result = await db.execute(text("""
        UPDATE efhc_core.users u
           SET is_vip=c.target,
               vip_since=CASE WHEN c.target THEN COALESCE(u.vip_since,:at) ELSE NULL END,
               vip_checked_at=:at,
               meta=CASE WHEN COALESCE(u.meta->>'temporal_energy_enabled','false')='true'
                         THEN u.meta
                         ELSE COALESCE(u.meta,'{}'::jsonb) ||
                              jsonb_build_object('temporal_energy_enabled',true,
                                  'temporal_cutover_at',CAST(:at AS timestamptz),
                                  'temporal_pre_anchor_vip_pending',true) END,
               updated_at=now()
          FROM unnest(CAST(:ids AS bigint[]),CAST(:targets AS boolean[]))
              AS c(global_id,target)
         WHERE u.global_id=c.global_id
        RETURNING u.global_id
    """), {"ids":ids,"targets":targets,"at":boundary})
    return len(result.fetchall())


class LateVipFinancialConflict(ValueError):
    """The candidate history cannot safely replace previously settled energy."""

    def __init__(self, owners: set[int], audit: list[dict[str, Any]], detail: dict[str, str]):
        super().__init__("late collection event requires non-monotonic financial reconciliation")
        self.owners = sorted(owners)
        self.audit = audit
        self.detail = detail


async def reconcile_late_positive_history(
    db: AsyncSession, *, start: datetime, end: datetime,
    observed_through: datetime, late_events: list[dict[str, Any]],
) -> dict[str, Any]:
    """Replay prospective evidence under collection and binding-history locks.

    Correct only proven prospective generation, preserving immutable panel
    anchors and existing exchanged totals. A deficit against settled exchanges
    requires explicit financial reconciliation; no EFHC balance/ledger rewrite.
    """
    if not late_events or end <= start:
        raise ValueError("invalid late VIP reconciliation window")
    for event in late_events:
        if not start <= event["effective_at"] < end:
            raise ValueError("late collection event requires historical reconciliation")
        anchor = (await db.execute(text("""
            SELECT tx_lt FROM efhc_core.vip_nft_owners
            WHERE nft_address=:item AND source='snapshot' AND observed_at<=:start
            ORDER BY observed_at DESC,tx_lt DESC LIMIT 1
        """), {"item": event["nft_address"], "start": start})).scalar_one_or_none()
        if anchor is None or int(anchor) >= int(event["tx_lt"]):
            raise ValueError("late collection event lacks prospective replay anchor")

    _, ownership = await read_collection_event_window(
        db, start=start, end=end, observed_through=observed_through,
    )
    history = VipWalletBindingHistory
    bindings = (await db.execute(select(history).where(
        history.wallet_address.in_({period.wallet for period in ownership}),
        history.eligible_from < end,
        or_(history.eligible_until.is_(None), history.eligible_until > start),
    ))).scalars().all()
    by_owner: dict[int, list[WalletPeriod]] = {}
    for row in bindings:
        left, right = max(start, row.eligible_from), min(end, row.eligible_until or end)
        if left < right:
            by_owner.setdefault(int(row.global_id), []).append(
                WalletPeriod(row.wallet_address, Interval(left, right)),
            )
    expected = {gid: verified_vip_intervals(ownership, bound)
                for gid, bound in by_owner.items()}
    existing: dict[int, list[Interval]] = {}
    prefixes: dict[int, int] = {}
    rows = (await db.execute(select(VipPeriod).order_by(
        VipPeriod.global_id, VipPeriod.vip_from,
    ))).scalars().all()
    for row in rows:
        gid = int(row.global_id)
        period = Interval(row.vip_from, row.vip_until)
        prior = existing.setdefault(gid, [])
        if (period.start < start or period.end > end
                or (prior and prior[-1].end >= period.start)
                or int(row.prefix_us) != prefixes.get(gid, 0)):
            raise ValueError("invalid existing VIP prefix history for reconciliation")
        prior.append(period)
        prefixes[gid] = prefixes.get(gid, 0) + (
            (period.end - period.start) // timedelta(microseconds=1)
        )
    held = set((await db.execute(text("""
        SELECT global_id FROM efhc_core.users
        WHERE COALESCE(meta->>'vip_late_financial_hold','false')='true'
    """))).scalars().all())
    audit: list[dict[str, Any]] = []
    corrections = []
    conflicts = []
    changed = 0
    from app.crud.temporal_energy_projection import (
        LateCheckpointConflict, reconcile_temporal_checkpoint_nocommit,
    )

    for gid in sorted(set(existing) | set(expected) | held):
        old = tuple(existing.get(gid, ()))
        new = expected.get(gid, ())
        if old == new and gid not in held:
            continue
        decreasing = any(not any(n.start <= p.start and p.end <= n.end for n in new)
                         for p in old)
        item_audit = {
            "global_id": gid,
            "previous": [[p.start.isoformat(), p.end.isoformat()] for p in old],
            "reconciled": [[p.start.isoformat(), p.end.isoformat()] for p in new],
        }
        # Raw evidence and owner locks live in the outer transaction.
        # Roll back only this owner's derived financial history on conflict.
        try:
            async with db.begin_nested():
                if old != new:
                    await db.execute(delete(VipPeriod.__table__).where(
                        VipPeriod.__table__.c.global_id == gid,
                    ))
                    prefix = 0
                    values = []
                    for period in new:
                        values.append({"global_id": gid, "vip_from": period.start,
                                       "vip_until": period.end, "prefix_us": prefix})
                        prefix += (period.end - period.start) // timedelta(microseconds=1)
                    if values:
                        await db.execute(insert(VipPeriod.__table__), values)
                if decreasing:
                    result = await reconcile_temporal_checkpoint_nocommit(
                        db, global_id=gid, as_of=datetime.now(UTC),
                    )
                    corrections.append({"global_id": gid, **result})
                if gid in held:
                    await db.execute(text("""
                        UPDATE efhc_core.users
                        SET meta=meta-'vip_late_financial_hold'-'vip_late_financial_conflict',
                            updated_at=now()
                        WHERE global_id=:gid
                    """), {"gid": gid})
        except LateCheckpointConflict as exc:
            conflicts.append(LateVipFinancialConflict({gid}, [item_audit], {
                "global_id": str(gid), **exc.detail,
            }))
            continue
        audit.append(item_audit)
        changed += int(old != new)

    return {"owners_changed": changed, "interval_audit": audit,
            "checkpoint_corrections": corrections, "conflicts": conflicts}


# Exceptional records use persistent settings, not transient scheduler logs.
LATE_CONFLICT_PREFIX = "scheduler.vip_collection.late_conflict."


async def pending_late_conflicts(db: AsyncSession) -> dict[str, dict[str, Any]]:
    rows = (await db.execute(text("""
        SELECT key,value FROM efhc_core.app_settings
        WHERE starts_with(key,:prefix)
          AND CASE WHEN starts_with(key,:prefix)
                   THEN CAST(value AS jsonb)->>'status'='pending'
                   ELSE false END
        ORDER BY key
    """), {"prefix": LATE_CONFLICT_PREFIX})).all()
    return {key.removeprefix(LATE_CONFLICT_PREFIX): json.loads(value)
            for key, value in rows}


async def lock_late_replay_owners(db: AsyncSession, *, start: datetime, end: datetime) -> None:
    """Outer transaction locks survive rollback of the correction savepoint."""
    await db.execute(text("""
        SELECT u.global_id FROM efhc_core.users u
        WHERE EXISTS (SELECT 1 FROM efhc_core.vip_periods v
                      WHERE v.global_id=u.global_id)
           OR EXISTS (SELECT 1 FROM efhc_core.vip_wallet_binding_history h
                      WHERE h.global_id=u.global_id AND h.eligible_from<:end
                        AND (h.eligible_until IS NULL OR h.eligible_until>:start))
           OR COALESCE(u.meta->>'vip_late_financial_hold','false')='true'
        ORDER BY u.global_id FOR UPDATE OF u NOWAIT
    """), {"start": start, "end": end})


def late_event_record(event: dict[str, Any]) -> dict[str, Any]:
    return {
        "nft_address": event["nft_address"], "nft_index": str(event["nft_index"]),
        "tx_lt": str(event["tx_lt"]), "tx_hash": event["tx_hash"],
        "old_wallet_address": event["old_wallet_address"],
        "wallet_address": event["wallet_address"],
        "effective_at": event["effective_at"].isoformat(),
    }


async def record_late_financial_conflict(
    db: AsyncSession, *, events: list[dict[str, Any]],
    conflict: LateVipFinancialConflict,
) -> int:
    """Durable idempotent evidence and owner hold, outside failed savepoint."""
    created = 0
    for event in events:
        record = late_event_record(event)
        payload = json.dumps({"status": "pending", "event": record}, sort_keys=True)
        result = await db.execute(text("""
            INSERT INTO efhc_core.app_settings(key,value) VALUES(:key,:value)
            ON CONFLICT(key) DO NOTHING RETURNING key
        """), {"key": LATE_CONFLICT_PREFIX + record["tx_hash"], "value": payload})
        created += int(result.scalar_one_or_none() is not None)
    holds = await db.execute(text("""
        UPDATE efhc_core.users
        SET meta=COALESCE(meta,'{}'::jsonb) ||
            jsonb_build_object('vip_late_financial_hold',true,
                               'vip_late_financial_conflict',CAST(:detail AS jsonb)),
            updated_at=now()
        WHERE global_id=ANY(CAST(:ids AS bigint[]))
          AND (COALESCE(meta->>'vip_late_financial_hold','false')<>'true'
               OR meta->'vip_late_financial_conflict' IS DISTINCT FROM CAST(:detail AS jsonb))
        RETURNING global_id
    """), {"ids": conflict.owners, "detail": json.dumps(conflict.detail, sort_keys=True)})
    if created or holds.first() is not None:
        from app.crud.scheduler_maintenance_crud import insert_ton_candidate_diagnostic
        await insert_ton_candidate_diagnostic(db, {
            "task_name": "vip_late_financial_conflict", "status": "pending",
            "error_text": str(conflict), "duration": 0,
            "payload": json.dumps({"event_hashes": [e["tx_hash"] for e in events],
                                   "owners": conflict.owners, "detail": conflict.detail,
                                   "interval_audit": conflict.audit}, sort_keys=True),
        })
    return created


async def resolve_late_financial_conflicts(
    db: AsyncSession, *, pending: dict[str, dict[str, Any]],
) -> None:
    """Only called after the complete pending evidence batch reconciles."""
    for event_hash, record in pending.items():
        await db.execute(text("""
            UPDATE efhc_core.app_settings SET value=:value,updated_at=now()
            WHERE key=:key
        """), {"key": LATE_CONFLICT_PREFIX + event_hash,
               "value": json.dumps({**record, "status": "resolved"}, sort_keys=True)})
    # Owner holds are cleared individually only by successful financial replay.


async def pending_late_replay_events(
    db: AsyncSession, pending: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Recover pending event evidence from the committed central registry."""
    records = []
    if not pending:
        return records
    rows = (await db.execute(select(VipNftOwner).where(
        VipNftOwner.source == "transfer",
        VipNftOwner.tx_hash.in_(list(pending)),
    ))).scalars().all()
    by_hash = {row.tx_hash: row for row in rows}
    if len(rows) != len(pending) or set(by_hash) != set(pending):
        raise ValueError("pending late event missing or ambiguous in central registry")
    for event_hash, state in pending.items():
        row = by_hash[event_hash]
        event = {name: getattr(row, name) for name in (
            "nft_address", "nft_index", "tx_lt", "tx_hash", "old_wallet_address",
            "wallet_address", "effective_at",
        )}
        if late_event_record(event) != state["event"]:
            raise ValueError("pending late evidence differs from central registry")
        records.append(event)
    return records
