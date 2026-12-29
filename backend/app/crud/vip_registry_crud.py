(
    'Collection evidence persistence. Callers own transaction '
    'boundaries.'
)

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, cast

from app.domain.temporal_energy import (
    VIP_CAPACITY_CUTOVER_KEY,
    CountedVipPeriod,
    Interval,
    WalletPeriod,
    verified_counted_vip_intervals,
)
from app.models.vip_registry_models import (
    VipNftOwner,
    VipPeriod,
    VipWalletBindingHistory,
)
from app.models.wallets_models import WalletBinding
from sqlalchemy import Table, delete, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession


async def try_collection_lock(db: AsyncSession) -> bool:
    result = await db.execute(
        text(
            
                "SELECT pg_try_advisory_xact_lock(hashtextextended('efh"
                "c.vip.collection', 0))"
            
        )
    )
    return bool(result.scalar_one())


async def lock_binding_history_write(db: AsyncSession) -> None:
    (
        'Shared transaction gate: history events may commit '
        'concurrently.'
    )
    await db.execute(
        text(
            
                "SELECT pg_advisory_xact_lock_shared(hashtextextended('"
                "efhc.vip.binding.history', 0))"
            
        )
    )


async def try_binding_history_finalization_lock(
    db: AsyncSession,
) -> bool:
    (
        'Do not advance a financial cursor past an in-flight binding '
        'event.'
    )
    result = await db.execute(
        text(
            
                "SELECT pg_try_advisory_xact_lock(hashtextextended('efh"
                "c.vip.binding.history', 0))"
            
        )
    )
    return bool(result.scalar_one())


async def current_rows(db: AsyncSession) -> dict[str, VipNftOwner]:
    result = await db.execute(
        select(VipNftOwner).where(
            VipNftOwner.source == "snapshot",
            VipNftOwner.superseded_at.is_(None),
        )
    )
    return {row.nft_address: row for row in result.scalars()}


async def transfer_rows(
    db: AsyncSession,
    *,
    from_time: datetime,
) -> dict[tuple[str, int], VipNftOwner]:
    result = await db.execute(
        select(VipNftOwner).where(
            VipNftOwner.source == "transfer",
            VipNftOwner.effective_at >= from_time,
        )
    )
    return {
        (row.nft_address, int(row.tx_lt)): row
        for row in result.scalars()
    }


async def supersede(
    db: AsyncSession, ids: list[int], observed_at: datetime
) -> None:
    if ids:
        await db.execute(
            update(VipNftOwner)
            .where(
                VipNftOwner.id.in_(ids),
                VipNftOwner.superseded_at.is_(None),
            )
            .values(superseded_at=observed_at)
        )


async def stage_evidence(
    db: AsyncSession, rows: list[dict[str, Any]]
) -> None:
    if rows:
        # Do not ignore uniqueness conflicts: a divergent replay must
        # roll
        # back rather than advance observation progress.
        await db.execute(
            insert(cast(Table, VipNftOwner.__table__)), rows
        )


async def wallet_in_current_vip_registry(
    db: AsyncSession, *, wallet_address: str
) -> bool:
    """Read-only indexed membership; never contacts the provider."""
    result = await db.execute(
        text("""
        SELECT EXISTS (
            SELECT 1 FROM efhc_core.vip_nft_owners
            WHERE wallet_address=:wallet AND source='snapshot'
              AND superseded_at IS NULL
        )
    """),
        {"wallet": wallet_address},
    )
    return bool(result.scalar_one())


async def current_direct_vip_global_ids(db: AsyncSession) -> set[int]:
    (
        'Current observed candidates only; not proof of temporal '
        'coverage.\n\n    OWNER: marketplace custody ends eligibility. '
        'Never join reported\n    beneficial ownership or use a sale '
        'label as a substitute for owner_address.\n    '
    )
    result = await db.execute(
        select(WalletBinding.global_id)
        .select_from(VipNftOwner)
        .join(
            WalletBinding,
            WalletBinding.wallet_address == VipNftOwner.wallet_address,
        )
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
    db: AsyncSession,
    *,
    global_id: int,
    wallet_id: int,
) -> bool:
    (
        'Record a prospective verified binding in its existing '
        'transaction.\n\n    Never infer an earlier interval from '
        'proof_verified_at or created_at.\n    A repeated proof or '
        'primary change preserves an existing open interval.\n    The '
        'binding row lock serializes capture with '
        'detach/reactivation.\n    '
    )
    wallet = (
        await db.execute(
            select(WalletBinding.wallet_address)
            .where(
                WalletBinding.id == wallet_id,
                WalletBinding.global_id == global_id,
                WalletBinding.is_active.is_(True),
                WalletBinding.proof_verified.is_(True),
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if wallet is None:
        raise ValueError(
            "verified wallet binding required for history capture"
        )
    prior = (
        await db.execute(
            select(VipWalletBindingHistory.global_id)
            .where(
                VipWalletBindingHistory.wallet_address == wallet,
                VipWalletBindingHistory.eligible_until.is_(None),
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if prior is not None:
        if int(prior) != global_id:
            raise ValueError(
                "open verified wallet history owner conflict"
            )
        return False
    await lock_binding_history_write(db)
    await db.execute(
        insert(cast(Table, VipWalletBindingHistory.__table__)).values(
            global_id=global_id,
            wallet_address=wallet,
            eligible_from=func.clock_timestamp(),
        )
    )
    return True


async def close_ineligible_bindings(
    db: AsyncSession,
    *,
    global_id: int,
    wallet_address: str | None = None,
) -> None:
    (
        'Close only open intervals whose verified active binding no '
        'longer exists.\n\n    Called after a binding mutation, inside '
        'the same transaction. A remaining\n    verified wallet is not '
        'closed; a concurrent new active binding is not\n    mistaken '
        'for a removed one. The database statement clock gives one\n   '
        ' prospective boundary. No NFT/energy/ledger mutation occurs '
        'here.\n    '
    )
    history = VipWalletBindingHistory
    still_verified = (
        select(WalletBinding.id)
        .where(
            WalletBinding.global_id == history.global_id,
            WalletBinding.wallet_address == history.wallet_address,
            WalletBinding.is_active.is_(True),
            WalletBinding.proof_verified.is_(True),
        )
        .correlate(history)
        .exists()
    )
    stmt = update(history).where(
        history.global_id == global_id,
        history.eligible_until.is_(None),
        ~still_verified,
    )
    if wallet_address is not None:
        stmt = stmt.where(history.wallet_address == wallet_address)
    await lock_binding_history_write(db)
    await db.execute(
        stmt.values(eligible_until=func.statement_timestamp())
    )


async def bootstrap_verified_bindings(db: AsyncSession) -> int:
    (
        'One-time prospective capture; caller owns marker and '
        'transaction.\n\n    Lock active verified bindings before '
        'capture. A conflicting open interval\n    for a different '
        'owner is an integrity error, not something to ignore.\n    '
        'Never backdate to a historical proof or wallet creation '
        'timestamp.\n    '
    )
    result = await db.execute(
        text(
            '\n        WITH locked AS MATERIALIZED (\n            '
            'SELECT w.global_id, w.wallet_address\n              FROM '
            'efhc_core.wallet_bindings AS w\n             WHERE '
            'w.is_active IS TRUE AND w.proof_verified IS TRUE\n        '
            '     ORDER BY w.id FOR UPDATE\n        ), added AS (\n    '
            '        INSERT INTO efhc_core.vip_wallet_binding_history\n'
            '                (global_id, wallet_address, '
            'eligible_from)\n            SELECT l.global_id, '
            'l.wallet_address, clock_timestamp()\n              FROM '
            'locked AS l\n             WHERE NOT EXISTS (\n            '
            '    SELECT 1 FROM efhc_core.vip_wallet_binding_history AS '
            'h\n                 WHERE h.wallet_address=l.wallet_addres'
            's\n                   AND h.global_id=l.global_id AND '
            'h.eligible_until IS NULL\n             )\n            '
            'RETURNING id\n        )\n        SELECT count(*) FROM '
            'added\n    '
        )
    )
    return int(result.scalar_one())


async def read_vip_capacity_cutover(
    db: AsyncSession,
) -> datetime | None:
    (
        'Immutable prospective marker; absence means historical OR '
        'only.'
    )
    value = (
        await db.execute(
            text(
                
                    'SELECT CAST(value AS timestamptz) FROM '
                    'efhc_core.app_settings WHERE key=:key'
                
            ),
            {"key": VIP_CAPACITY_CUTOVER_KEY},
        )
    ).scalar_one_or_none()
    if value is not None and (
        not isinstance(value, datetime) or value.utcoffset() is None
    ):
        raise ValueError("invalid VIP capacity cutover")
    return value


async def persist_verified_vip_window(
    db: AsyncSession,
    *,
    window: Interval,
    ownership: tuple[WalletPeriod, ...],
) -> int:
    (
        'Materialize confirmed Global ID VIP-status history, not a '
        'second status resolver.\n\n    The union of ownership/binding '
        'intersections is the account status\n    timeline. A finite '
        'vip_until is the confirmed-through boundary of an\n    '
        'ongoing interval until an actual detach/transfer proves its '
        'end.\n    Adjacent evidence extends the same row only for the '
        'same count;\n    overlapping evidence for one NFT never '
        'creates another allowance. A scheduler observation timestamp '
        'is\n    not an event boundary and must not be substituted for '
        'one.\n\n    This is NOT a provider verifier. The caller must '
        'establish a consistent complete collection event window\n    '
        'using the central feed and stored snapshot anchors; isolated '
        'snapshots\n    without event continuity must not call this '
        'function. Each\n    interval is intersected with actual '
        'recorded verified wallet bindings.\n    Owner locking '
        'serializes writes; append/adjacent extension and exact\n    '
        'replay are permitted, but late divergent history requires '
        'reconciliation.\n    No change to account VIP flag, energy, '
        'balances or ledger.\n    '
    )
    if not ownership:
        return 0
    if any(
        p.interval.start < window.start or p.interval.end > window.end
        for p in ownership
    ):
        raise ValueError("ownership outside qualified window")
    wallets = {p.wallet for p in ownership}
    history = VipWalletBindingHistory
    matches = (
        (
            await db.execute(
                select(history).where(
                    history.wallet_address.in_(wallets),
                    history.eligible_from < window.end,
                    or_(
                        history.eligible_until.is_(None),
                        history.eligible_until > window.start,
                    ),
                )
            )
        )
        .scalars()
        .all()
    )
    owners: dict[int, list[WalletPeriod]] = {}
    for row in matches:
        start = max(window.start, row.eligible_from)
        end = min(window.end, row.eligible_until or window.end)
        if start < end:
            owners.setdefault(int(row.global_id), []).append(
                WalletPeriod(row.wallet_address, Interval(start, end)),
            )
    cutover = await read_vip_capacity_cutover(db)
    changed = 0
    for gid, bindings in sorted(owners.items()):
        periods = verified_counted_vip_intervals(
            ownership, bindings, cutover
        )
        if not periods:
            continue
        await db.execute(
            text(
                "SELECT global_id FROM efhc_core.users "
                "WHERE global_id=:gid FOR UPDATE NOWAIT"
            ),
            {"gid": gid},
        )
        latest = (
            await db.execute(
                select(VipPeriod)
                .where(
                    VipPeriod.global_id == gid,
                )
                .order_by(VipPeriod.vip_from.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        for counted in periods:
            period = counted.interval
            if latest is not None and period.start < latest.vip_until:
                # Exact/contained replay is a no-op; never silently
                # rewrite
                # earlier financial history or bridge an unknown
                # interval.
                existing = (
                    await db.execute(
                        select(VipPeriod)
                        .where(
                            VipPeriod.global_id == gid,
                            VipPeriod.vip_from <= period.start,
                        )
                        .order_by(VipPeriod.vip_from.desc())
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if (
                    existing is not None
                    and existing.vip_until >= period.end
                    and existing.nft_count == counted.nft_count
                ):
                    continue
                raise ValueError(
                    
                        'late or overlapping verified VIP period '
                        'requires reconciliation'
                    
                )
            if (
                latest is not None
                and period.start == latest.vip_until
                and latest.nft_count == counted.nft_count
            ):
                latest.vip_until = period.end
            else:
                prefix = (
                    0
                    if latest is None
                    else (
                        int(latest.prefix_us)
                        + (latest.vip_until - latest.vip_from)
                        // timedelta(microseconds=1)
                    )
                )
                latest = VipPeriod(
                    global_id=gid,
                    vip_from=period.start,
                    vip_until=period.end,
                    prefix_us=prefix,
                    nft_count=counted.nft_count,
                )
                db.add(latest)
            changed += 1
        await db.flush()
    return changed


async def relevant_nft_window(
    db: AsyncSession,
    *,
    start: datetime,
    end: datetime,
) -> tuple[list[tuple], list[tuple]]:
    (
        'Select collection items touching recorded eligible wallets, '
        'not users.\n\n    Include current and superseded snapshot '
        'owners and both sides of observed\n    transfers. Fetch all '
        'recorded transfers for selected items up to the\n    upper '
        'boundary so the exact predecessor chain can verify '
        'continuity.\n    '
    )
    rows = (
        await db.execute(
            text(
                '\n        WITH eligible AS MATERIALIZED (\n           '
                ' SELECT DISTINCT wallet_address\n              FROM '
                'efhc_core.vip_wallet_binding_history\n             '
                'WHERE eligible_from < :end\n               AND '
                '(eligible_until IS NULL OR eligible_until > :start)\n '
                '       ), touched AS (\n            SELECT DISTINCT '
                'n.nft_address\n              FROM '
                'efhc_core.vip_nft_owners n\n              JOIN '
                'eligible e ON e.wallet_address=n.wallet_address\n     '
                '                            OR '
                'e.wallet_address=n.old_wallet_address\n             '
                "WHERE (n.source='snapshot'\n                    AND "
                '(n.superseded_at IS NULL OR n.superseded_at >= '
                ":start))\n                OR (n.source='transfer' AND "
                'n.effective_at >= :start\n                    AND '
                'n.effective_at <= :end)\n        )\n        SELECT '
                'n.nft_address,n.nft_index,n.wallet_address,n.reported_'
                'real_owner,\n               n.on_sale,n.tx_lt\n       '
                '   FROM efhc_core.vip_nft_owners n JOIN touched t '
                'USING(nft_address)\n         WHERE '
                "n.source='snapshot' AND n.superseded_at IS NULL\n     "
                '    ORDER BY n.nft_address\n    '
            ),
            {"start": start, "end": end},
        )
    ).all()
    items = [
        (r[0], int(r[1]), r[2], r[3], bool(r[4]), int(r[5]))
        for r in rows
    ]
    if not items:
        return [], []
    events = (
        await db.execute(
            text(
                '\n        SELECT nft_address,old_wallet_address,wallet'
                '_address,tx_lt,tx_hash,effective_at\n          FROM '
                'efhc_core.vip_nft_owners\n         WHERE '
                "source='transfer' AND nft_address=ANY(CAST(:items AS "
                'text[]))\n           AND effective_at >= :lower AND '
                'effective_at <= :end\n         ORDER BY '
                'tx_lt,nft_address\n    '
            ),
            {
                "items": [r[0] for r in items],
                "lower": start - timedelta(seconds=60),
                "end": end,
            },
        )
    ).all()
    return items, [
        (r[0], r[1], r[2], int(r[3]), r[4], r[5]) for r in events
    ]


async def read_collection_event_window(
    db: AsyncSession,
    *,
    start: datetime,
    end: datetime,
    observed_through: datetime,
) -> tuple[int, tuple[WalletPeriod, ...]]:
    (
        'Replay stored transfers against snapshot anchors, with no '
        'provider calls.\n\n    The collection feed is '
        'provider-attested, not independent consensus proof.\n    A '
        'first-seen snapshot supplies no pre-observation ownership by '
        'itself;\n    a consistent recorded acquisition can establish '
        'an earlier boundary.\n    All persisted transfers after the '
        'selected anchor are replayed, including\n    those after end, '
        'to check the current owner before clipping the window.\n    '
    )
    rows = (
        await db.execute(
            text(
                '\n        SELECT n.nft_address,n.wallet_address,n.tx_l'
                't,\n               a.wallet_address,a.tx_lt,a.observed'
                '_at\n          FROM efhc_core.vip_nft_owners n\n      '
                '    JOIN LATERAL (\n            SELECT '
                'h.wallet_address,h.tx_lt,h.observed_at\n              '
                'FROM efhc_core.vip_nft_owners h\n             WHERE '
                "h.nft_address=n.nft_address AND h.source='snapshot'\n "
                '            ORDER BY (h.observed_at<=:start) DESC,\n  '
                '                    CASE WHEN h.observed_at<=:start '
                'THEN h.observed_at END DESC,\n                      '
                'h.observed_at ASC,h.tx_lt DESC\n             LIMIT 1\n'
                '          ) a ON true\n         WHERE '
                "n.source='snapshot' AND n.superseded_at IS NULL\n     "
                '    ORDER BY n.nft_address\n    '
            ),
            {"start": start},
        )
    ).all()
    events = (
        await db.execute(
            text(
                '\n        SELECT nft_address,old_wallet_address,wallet'
                '_address,tx_lt,effective_at\n          FROM '
                'efhc_core.vip_nft_owners\n         WHERE '
                "source='transfer' AND effective_at<=:observed\n       "
                '  ORDER BY nft_address,tx_lt\n    '
            ),
            {"observed": observed_through},
        )
    ).all()
    grouped: dict[str, list] = {}
    for event in events:
        grouped.setdefault(event[0], []).append(event)
    periods: list[WalletPeriod] = []
    for item, current, current_lt, owner, anchor_lt, anchor_at in rows:
        item_events = grouped.get(item, [])
        left = max(start, anchor_at)
        prior_time = None
        if anchor_at > start:
            # A new item can first appear in a snapshot after a
            # recovered
            # transfer. Use the earliest recorded acquisition, not the
            # observation time, after checking its chain reaches the
            # anchor.
            # Never infer the old owner's time before that first
            # transfer.
            before_anchor = [
                event for event in item_events if event[3] <= anchor_lt
            ]
            if before_anchor:
                first = before_anchor[0]
                chain_owner = first[2]
                chain_time = first[4]
                if chain_time > anchor_at:
                    raise ValueError(
                        "collection transfer postdates snapshot anchor"
                    )
                for _, old, new, _, when in before_anchor[1:]:
                    if (
                        old != chain_owner
                        or when < chain_time
                        or when > anchor_at
                    ):
                        raise ValueError(
                            
                                'incomplete collection ownership event '
                                'chain'
                            
                        )
                    chain_owner, chain_time = new, when
                if chain_owner != owner:
                    raise ValueError(
                        
                            'collection event chain does not reach '
                            'snapshot anchor'
                        
                    )
                owner, anchor_lt = first[2], first[3]
                left = max(start, first[4])
                prior_time = first[4]
        for _, old, new, lt, when in item_events:
            if lt <= anchor_lt:
                continue
            if (
                lt > current_lt
                or old != owner
                or (prior_time is not None and when < prior_time)
            ):
                raise ValueError(
                    "incomplete collection ownership event chain"
                )
            right = min(end, when)
            if left < right:
                periods.append(
                    WalletPeriod(owner, Interval(left, right), item)
                )
            owner = new
            left = max(left, when)
            prior_time = when
        if owner != current:
            raise ValueError(
                "collection event chain does not reach snapshot"
            )
        if left < end:
            periods.append(
                WalletPeriod(owner, Interval(left, end), item)
            )
    return len(rows), tuple(periods)


async def enroll_qualified_temporal_owners(
    db: AsyncSession,
    *,
    allowed_ids: set[int],
    window: Interval,
    ownership: tuple[WalletPeriod, ...],
) -> int:
    (
        'Explicitly authorized, evidence-gated prospective cutover.\n\n'
        '    Caller owns the collection transaction. No provider '
        'calls, no energy\n    writes, and no historical '
        'recalculation. Preserve existing settled\n    amounts and '
        'flag pre-anchor proven periods for separate reconciliation.\n '
        '   An empty allowlist never changes an account.\n    '
    )
    from datetime import UTC

    from app.crud.temporal_energy_projection import (
        project_owner_generation,
    )

    if not allowed_ids:
        return 0
    ending = sorted(
        {p.wallet for p in ownership if p.interval.end == window.end}
    )
    if not ending:
        return 0
    candidates = (
        (
            await db.execute(
                text((
                    '\n        SELECT u.global_id\n          FROM '
                    'efhc_core.users u\n         WHERE '
                    'u.global_id=ANY(CAST(:ids AS bigint[]))\n         '
                    '  AND u.is_active AND NOT u.is_vip\n           '
                    "AND COALESCE(u.meta->>'temporal_energy_enabled','f"
                    "alse')<>'true'\n           AND EXISTS (\n         "
                    '       SELECT 1 FROM efhc_core.wallet_bindings w\n'
                    '                JOIN efhc_core.vip_wallet_binding_'
                    'history h\n                  ON '
                    'h.global_id=w.global_id AND '
                    'h.wallet_address=w.wallet_address\n               '
                    ' JOIN efhc_core.vip_nft_owners n ON '
                    'n.wallet_address=w.wallet_address\n               '
                    ' JOIN efhc_core.vip_periods v ON '
                    'v.global_id=w.global_id\n                WHERE '
                    'w.global_id=u.global_id AND w.is_active AND '
                    'w.proof_verified\n                  AND '
                    'w.wallet_address=ANY(CAST(:wallets AS text[]))\n  '
                    '                AND h.eligible_until IS NULL AND '
                    'h.eligible_from<:boundary\n                  AND '
                    "n.source='snapshot' AND n.superseded_at IS NULL\n "
                    '                 AND v.vip_from<:boundary AND '
                    'v.vip_until>=:boundary\n           )\n         '
                    'ORDER BY u.global_id FOR UPDATE OF u SKIP LOCKED\n'
                    '    '
                )),
                {
                    "ids": sorted(allowed_ids),
                    "wallets": ending,
                    "boundary": window.end,
                },
            )
        )
        .scalars()
        .all()
    )
    enrolled = 0
    for gid in candidates:
        boundary = datetime.now(UTC)
        await project_owner_generation(
            db, global_ids=[int(gid)], as_of=boundary
        )
        # Lock the immutable prospective baseline by retaining the
        # existing
        # checkpoint and amount. The first financial settlement
        # materializes
        # these into a per-panel anchor. The legacy paths are fenced off
        # by
        # the owner marker in this same transaction.
        result = await db.execute(
            text(
                '\n            UPDATE efhc_core.users u\n              '
                " SET meta=COALESCE(u.meta,'{}'::jsonb) ||\n           "
                "         jsonb_build_object('temporal_energy_enabled',"
                'true,\n                        '
                "'temporal_cutover_at',CAST(:at AS timestamptz),\n     "
                "                   'temporal_pre_anchor_vip_pending',E"
                'XISTS (\n                            SELECT 1 FROM '
                'efhc_core.panels p\n                            JOIN '
                'efhc_core.vip_periods v USING(global_id)\n            '
                '                WHERE p.global_id=u.global_id\n       '
                '                       AND '
                "COALESCE(p.meta->>'protectively_voided','false')<>'tru"
                "e'\n                              AND (p.is_active OR "
                'p.is_archived)\n                              AND '
                'v.vip_from<LEAST(p.last_generated_at,p.expires_at)\n  '
                '                            AND '
                'v.vip_until>p.activated_at\n                        '
                ')),\n                   updated_at=now()\n            '
                ' WHERE u.global_id=:gid\n               AND '
                "COALESCE(u.meta->>'temporal_energy_enabled','false')<>"
                "'true'\n            RETURNING global_id\n        "
            ),
            {"gid": int(gid), "at": boundary},
        )
        if result.scalar_one_or_none() is not None:
            enrolled += 1
    return enrolled


async def enroll_base_temporal_batch(
    db: AsyncSession, *, batch_size: int
) -> int:
    (
        'One explicitly enabled, owner-locked prospective base cohort '
        'batch.\n\n    Only after a qualified collection pass, under '
        'its collection lock.\n    Legacy VIP without any active '
        'verified binding is not currently eligible.\n    Revoke that '
        'flag atomically with prospective BASE cutover; keep legacy '
        'VIP\n    with verified bindings, proven periods and direct '
        'NFT candidates excluded.\n    No inference about historic '
        'ownership; balances/checkpoints stay unchanged.\n    '
    )
    from datetime import UTC

    from app.crud.temporal_energy_projection import (
        project_owner_generation,
    )

    if batch_size == 0:
        return 0
    if not 1 <= batch_size <= 1000:
        raise ValueError("invalid base temporal batch")
    ids = [
        int(gid)
        for gid in (
            await db.execute(
                text(
                    '\n        SELECT u.global_id FROM efhc_core.users '
                    'u\n        WHERE u.is_active\n          AND (NOT '
                    'u.is_vip OR NOT EXISTS (\n              SELECT 1 '
                    'FROM efhc_core.wallet_bindings w\n              '
                    'WHERE w.global_id=u.global_id AND w.is_active AND '
                    'w.proof_verified\n          ))\n          AND '
                    "COALESCE(u.meta->>'temporal_energy_enabled','false"
                    "')<>'true'\n          AND NOT EXISTS (\n          "
                    '    SELECT 1 FROM efhc_core.vip_periods v WHERE '
                    'v.global_id=u.global_id\n          )\n          '
                    'AND NOT EXISTS (\n              SELECT 1 FROM '
                    'efhc_core.wallet_bindings w\n              JOIN '
                    'efhc_core.vip_nft_owners n ON '
                    'n.wallet_address=w.wallet_address\n              '
                    'WHERE w.global_id=u.global_id AND w.is_active AND '
                    'w.proof_verified\n                AND '
                    "n.source='snapshot' AND n.superseded_at IS NULL\n "
                    '         )\n        ORDER BY u.is_vip DESC, '
                    'u.global_id LIMIT :lim FOR UPDATE OF u SKIP '
                    'LOCKED\n    '
                ),
                {"lim": batch_size},
            )
        )
        .scalars()
        .all()
    ]
    if not ids:
        return 0
    boundary = datetime.now(UTC)
    # All owners in the batch must pass the same exact balance/panel
    # guard.
    # A failed validation rolls the transaction back, never guesses a
    # baseline.
    await project_owner_generation(db, global_ids=ids, as_of=boundary)
    result = await db.execute(
        text(
            '\n        UPDATE efhc_core.users u\n           SET '
            "meta=COALESCE(u.meta,'{}'::jsonb) ||\n               "
            "jsonb_build_object('temporal_energy_enabled',true,\n      "
            "             'temporal_cutover_at',CAST(:at AS "
            'timestamptz),\n                   '
            "'temporal_pre_anchor_vip_pending',true),\n               "
            'is_vip=false,\n               vip_since=CASE WHEN '
            'u.is_vip THEN NULL ELSE u.vip_since END,\n               '
            'vip_checked_at=CASE WHEN u.is_vip THEN CAST(:at AS '
            'timestamptz) ELSE u.vip_checked_at END,\n               '
            'updated_at=now()\n         WHERE '
            'u.global_id=ANY(CAST(:ids AS bigint[]))\n           AND '
            '(NOT u.is_vip OR NOT EXISTS (\n               SELECT 1 '
            'FROM efhc_core.wallet_bindings w\n               WHERE '
            'w.global_id=u.global_id AND w.is_active AND '
            'w.proof_verified\n           ))\n           AND '
            "COALESCE(u.meta->>'temporal_energy_enabled','false')<>'tru"
            "e'\n        RETURNING u.global_id\n    "
        ),
        {"ids": ids, "at": boundary},
    )
    changed = len(result.fetchall())
    if changed != len(ids):
        raise RuntimeError(
            "base temporal enrollment changed under owner lock"
        )
    return changed


async def reconcile_unbound_vip_batch(
    db: AsyncSession, *, batch_size: int = 1000
) -> int:
    (
        'Current VIP requires at least one active verified wallet, '
        'independently of TON.\n\n    Local absence is definitive for '
        'current eligibility, not historic NFT\n    ownership. Legacy '
        'owners switch atomically to the protected temporal\n    '
        'projection; settled amounts and existing intervals are '
        'preserved.\n    '
    )
    from datetime import UTC

    from app.crud.temporal_energy_projection import (
        project_owner_generation,
    )

    if not 1 <= batch_size <= 1000:
        raise ValueError("invalid unbound VIP batch")
    rows = (
        await db.execute(
            text(
                '\n        SELECT u.global_id,\n               '
                "COALESCE(u.meta->>'temporal_energy_enabled','false')='"
                "true' AS temporal\n        FROM efhc_core.users u\n   "
                '     WHERE u.is_active AND u.is_vip\n          AND '
                'NOT EXISTS (\n              SELECT 1 FROM '
                'efhc_core.wallet_bindings w\n              WHERE '
                'w.global_id=u.global_id AND w.is_active AND '
                'w.proof_verified\n          )\n        ORDER BY '
                'u.global_id LIMIT :lim FOR UPDATE OF u SKIP LOCKED\n  '
                '  '
            ),
            {"lim": batch_size},
        )
    ).all()
    if not rows:
        return 0
    ids = [int(row[0]) for row in rows]
    legacy = [int(row[0]) for row in rows if not row[1]]
    boundary = datetime.now(UTC)
    if legacy:
        await project_owner_generation(
            db, global_ids=legacy, as_of=boundary
        )
    result = await db.execute(
        text(
            '\n        UPDATE efhc_core.users u\n           SET '
            'is_vip=false, vip_since=NULL, vip_checked_at=:at,\n       '
            "        meta=CASE WHEN COALESCE(u.meta->>'temporal_energy_"
            "enabled','false')='true'\n                         THEN "
            'u.meta\n                         ELSE '
            "COALESCE(u.meta,'{}'::jsonb) ||\n                         "
            "     jsonb_build_object('temporal_energy_enabled',true,\n "
            '                                 '
            "'temporal_cutover_at',CAST(:at AS timestamptz),\n         "
            "                         'temporal_pre_anchor_vip_pending'"
            ',true) END,\n               updated_at=now()\n         '
            'WHERE u.global_id=ANY(CAST(:ids AS bigint[])) AND '
            'u.is_active AND u.is_vip\n           AND NOT EXISTS (\n   '
            '            SELECT 1 FROM efhc_core.wallet_bindings w\n   '
            '            WHERE w.global_id=u.global_id AND w.is_active '
            'AND w.proof_verified\n           )\n        RETURNING '
            'u.global_id\n    '
        ),
        {"ids": ids, "at": boundary},
    )
    return len(result.fetchall())


async def reconcile_registry_vip_status(
    db: AsyncSession,
    *,
    global_id: int | None = None,
    batch_size: int = 1000,
) -> int:
    (
        'Current status from the local collection registry, not '
        'financial proof.\n\n    One or more active verified '
        'direct-owner wallets is sufficient. A complete\n    cached '
        'observation is required to infer non-membership for bound '
        'owners;\n    no eligible binding independently implies false. '
        'No provider calls and\n    no historical interval or balance '
        'writes. Legacy owners changing status\n    enter protected '
        'temporal accounting in the same transaction.\n    '
    )
    from datetime import UTC

    from app.crud.temporal_energy_projection import (
        project_owner_generation,
    )

    if not 1 <= batch_size <= 1000:
        raise ValueError("invalid registry VIP batch")
    if global_id is not None:
        await db.execute(
            text(
                
                    'SELECT global_id FROM efhc_core.users WHERE '
                    'global_id=:gid FOR UPDATE'
                
            ),
            {"gid": global_id},
        )
    rows = (
        await db.execute(
            text(
                '\n        WITH direct AS MATERIALIZED (\n            '
                'SELECT DISTINCT w.global_id\n            FROM '
                'efhc_core.wallet_bindings w\n            JOIN '
                'efhc_core.vip_nft_owners n ON '
                'n.wallet_address=w.wallet_address\n            WHERE '
                'w.is_active AND w.proof_verified\n              AND '
                "n.source='snapshot' AND n.superseded_at IS NULL\n     "
                '         AND (CAST(:gid AS bigint) IS NULL OR '
                'w.global_id=:gid)\n        ), ready AS (\n            '
                'SELECT EXISTS (\n                SELECT 1 FROM '
                'efhc_core.app_settings\n                WHERE '
                "key='scheduler.vip_collection.observation'\n          "
                '  ) AS available\n        )\n        SELECT '
                'u.global_id, d.global_id IS NOT NULL AS target,\n     '
                "          COALESCE(u.meta->>'temporal_energy_enabled',"
                "'false')='true' AS temporal\n        FROM "
                'efhc_core.users u\n        LEFT JOIN direct d '
                'USING(global_id)\n        CROSS JOIN ready r\n        '
                'WHERE u.is_active\n          AND (CAST(:gid AS '
                'bigint) IS NULL OR u.global_id=:gid)\n          AND '
                '(\n              (d.global_id IS NOT NULL AND (NOT '
                'u.is_vip OR\n                  '
                "COALESCE(u.meta->>'temporal_energy_enabled','false')<>"
                "'true'))\n              OR (u.is_vip AND d.global_id "
                'IS NULL AND (\n                  r.available OR NOT '
                'EXISTS (\n                      SELECT 1 FROM '
                'efhc_core.wallet_bindings w\n                      '
                'WHERE w.global_id=u.global_id AND w.is_active AND '
                'w.proof_verified\n                  )\n              '
                '))\n          )\n        ORDER BY u.global_id LIMIT '
                ':lim FOR UPDATE OF u SKIP LOCKED\n    '
            ),
            {"gid": global_id, "lim": batch_size},
        )
    ).all()
    if not rows:
        return 0
    ids = [int(row[0]) for row in rows]
    targets = [bool(row[1]) for row in rows]
    legacy = [int(row[0]) for row in rows if not row[2]]
    boundary = datetime.now(UTC)
    if legacy:
        await project_owner_generation(
            db, global_ids=legacy, as_of=boundary
        )
    result = await db.execute(
        text(
            '\n        UPDATE efhc_core.users u\n           SET '
            'is_vip=c.target,\n               vip_since=CASE WHEN '
            'c.target THEN COALESCE(u.vip_since,:at) ELSE NULL END,\n  '
            '             vip_checked_at=:at,\n               '
            "meta=CASE WHEN COALESCE(u.meta->>'temporal_energy_enabled'"
            ",'false')='true'\n                         THEN u.meta\n  "
            "                       ELSE COALESCE(u.meta,'{}'::jsonb) "
            '||\n                              '
            "jsonb_build_object('temporal_energy_enabled',true,\n      "
            "                            'temporal_cutover_at',CAST(:at"
            ' AS timestamptz),\n                                  '
            "'temporal_pre_anchor_vip_pending',true) END,\n            "
            '   updated_at=now()\n          FROM unnest(CAST(:ids AS '
            'bigint[]),CAST(:targets AS boolean[]))\n              AS '
            'c(global_id,target)\n         WHERE '
            'u.global_id=c.global_id\n        RETURNING u.global_id\n  '
            '  '
        ),
        {"ids": ids, "targets": targets, "at": boundary},
    )
    return len(result.fetchall())


async def reconcile_late_positive_history(
    db: AsyncSession,
    *,
    start: datetime,
    end: datetime,
    observed_through: datetime,
    late_events: list[dict[str, Any]],
) -> dict[str, Any]:
    (
        'Replay prospective evidence under collection and '
        'binding-history locks.\n\n    Correct only proven prospective '
        'generation, preserving immutable panel\n    anchors and '
        'existing exchanged totals. A negative energy residual is\n    '
        'allowed; future generation covers it. No EFHC balance/ledger '
        'rewrite.\n    '
    )
    if not late_events or end <= start:
        raise ValueError("invalid late VIP reconciliation window")
    for event in late_events:
        if not start <= event["effective_at"] < end:
            raise ValueError(
                
                    'late collection event requires historical '
                    'reconciliation'
                
            )
        anchor = (
            await db.execute(
                text(
                    '\n            SELECT tx_lt FROM '
                    'efhc_core.vip_nft_owners\n            WHERE '
                    "nft_address=:item AND source='snapshot' AND "
                    'observed_at<=:start\n            ORDER BY '
                    'observed_at DESC,tx_lt DESC LIMIT 1\n        '
                ),
                {"item": event["nft_address"], "start": start},
            )
        ).scalar_one_or_none()
        if anchor is None or int(anchor) >= int(event["tx_lt"]):
            raise ValueError(
                "late collection event lacks prospective replay anchor"
            )

    _, ownership = await read_collection_event_window(
        db,
        start=start,
        end=end,
        observed_through=observed_through,
    )
    history = VipWalletBindingHistory
    bindings = (
        (
            await db.execute(
                select(history).where(
                    history.wallet_address.in_(
                        {period.wallet for period in ownership}
                    ),
                    history.eligible_from < end,
                    or_(
                        history.eligible_until.is_(None),
                        history.eligible_until > start,
                    ),
                )
            )
        )
        .scalars()
        .all()
    )
    by_owner: dict[int, list[WalletPeriod]] = {}
    for row in bindings:
        left, right = (
            max(start, row.eligible_from),
            min(end, row.eligible_until or end),
        )
        if left < right:
            by_owner.setdefault(int(row.global_id), []).append(
                WalletPeriod(row.wallet_address, Interval(left, right)),
            )
    cutover = await read_vip_capacity_cutover(db)
    expected = {
        gid: verified_counted_vip_intervals(ownership, bound, cutover)
        for gid, bound in by_owner.items()
    }
    existing: dict[int, list[CountedVipPeriod]] = {}
    prefixes: dict[int, int] = {}
    rows = (
        (
            await db.execute(
                select(VipPeriod).order_by(
                    VipPeriod.global_id,
                    VipPeriod.vip_from,
                )
            )
        )
        .scalars()
        .all()
    )
    for period_row in rows:
        gid = int(period_row.global_id)
        period = Interval(period_row.vip_from, period_row.vip_until)
        prior = existing.setdefault(gid, [])
        if (
            period.start < start
            or period.end > end
            or (prior and prior[-1].interval.end > period.start)
            or int(period_row.prefix_us) != prefixes.get(gid, 0)
        ):
            raise ValueError(
                "invalid existing VIP prefix history for reconciliation"
            )
        prior.append(CountedVipPeriod(period, period_row.nft_count))
        prefixes[gid] = prefixes.get(gid, 0) + (
            (period.end - period.start) // timedelta(microseconds=1)
        )
    changes: dict[int, tuple[CountedVipPeriod, ...]] = {}
    decreasing: set[int] = set()
    audit: list[dict[str, Any]] = []
    for gid in sorted(set(existing) | set(expected)):
        old = tuple(existing.get(gid, ()))
        new = expected.get(gid, ())
        if old == new:
            continue
        if any(
            not any(
                n.interval.start <= p.interval.start
                and p.interval.end <= n.interval.end
                and (n.nft_count or 1) >= (p.nft_count or 1)
                for n in new
            )
            for p in old
        ):
            decreasing.add(gid)
        changes[gid] = new
        audit.append(
            {
                "global_id": gid,
                "previous": [
                    [
                        p.interval.start.isoformat(),
                        p.interval.end.isoformat(),
                        p.nft_count,
                    ]
                    for p in old
                ],
                "reconciled": [
                    [
                        p.interval.start.isoformat(),
                        p.interval.end.isoformat(),
                        p.nft_count,
                    ]
                    for p in new
                ],
            }
        )
    # Collection lock serializes interval writers; owner lock serializes
    # settlement; exclusive binding gate freezes eligibility until
    # commit.
    from app.crud.temporal_energy_projection import (
        reconcile_temporal_checkpoint_nocommit,
    )

    correction_owners: list[int] = []
    for gid, new in changes.items():
        temporal_enabled = (
            await db.execute(
                text(
                    "\n            SELECT COALESCE(meta->>'temporal_ene"
                    "rgy_enabled','false')='true'\n            FROM "
                    'efhc_core.users WHERE global_id=:gid FOR UPDATE '
                    'NOWAIT\n        '
                ),
                {"gid": gid},
            )
        ).scalar_one()
        # Added VIP time can also affect an already-settled checkpoint.
        # Legacy owners still record new periods without rewriting their
        # baseline.
        if temporal_enabled or gid in decreasing:
            correction_owners.append(gid)
        await db.execute(
            delete(VipPeriod).where(VipPeriod.global_id == gid)
        )
        prefix = 0
        values = []
        for counted in new:
            period = counted.interval
            values.append(
                {
                    "global_id": gid,
                    "vip_from": period.start,
                    "vip_until": period.end,
                    "prefix_us": prefix,
                    "nft_count": counted.nft_count,
                }
            )
            prefix += (period.end - period.start) // timedelta(
                microseconds=1
            )
        if values:
            await db.execute(
                insert(cast(Table, VipPeriod.__table__)), values
            )
    corrections = []
    for gid in correction_owners:
        result = await reconcile_temporal_checkpoint_nocommit(
            db,
            global_id=gid,
            as_of=datetime.now(UTC),
        )
        corrections.append({"global_id": gid, **result})
    return {
        "owners_changed": len(changes),
        "interval_audit": audit,
        "checkpoint_corrections": corrections,
    }
