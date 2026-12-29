"""CRUD provider-neutral реферального домена EFHC."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, cast

from app.deps import d8, decode_cursor, encode_cursor
from app.lib.time import utcnow
from app.models.identity_models import UserIdentity
from app.models.panels_models import Panel
from app.models.referral_codes_models import ReferralCode
from app.models.referral_models import ReferralBonusLedger, ReferralLink
from app.models.transactions_models import EfhcTransferLog
from app.models.user_models import User
from app.schemas.referral_schemas import BonusRecordCreate
from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession


async def lock_referral_graph(db: AsyncSession) -> None:
    (
        'Serialize edge writers before acquiring any owner/provider '
        "row lock.\n\n    PostgreSQL's two-int advisory namespace is "
        'disjoint from the existing\n    one-bigint provider and '
        'reward locks. All late-link ingress must acquire\n    this '
        'lock before resolving/locking owners, never in reverse '
        'order.\n    '
    )
    await db.execute(
        text("SELECT pg_advisory_xact_lock(1162233923, 1)")
    )


async def has_verified_referral_account(
    db: AsyncSession,
    *,
    global_id: int,
    provider_tenant: str,
) -> bool:
    (
        'Defense in depth; caller still authenticates the specific '
        'provider.'
    )
    value = await db.scalar(
        select(UserIdentity.id)
        .where(
            UserIdentity.global_id == int(global_id),
            UserIdentity.provider_tenant == provider_tenant,
            UserIdentity.status == "active",
            UserIdentity.is_verified.is_(True),
            UserIdentity.verified_at.is_not(None),
        )
        .limit(1)
    )
    return value is not None


async def referral_ancestry_is_unsafe(
    db: AsyncSession,
    *,
    inviter_global_id: int,
    invitee_global_id: int,
) -> bool:
    (
        'Reject a proposed cycle or an already-corrupt rootless '
        'ancestry.\n\n    The graph lock must be held in the caller '
        'transaction. Since the unique\n    invitee key defines one '
        'parent, a healthy ancestry necessarily has a\n    root. UNION '
        '(rather than UNION ALL) also terminates on corrupt cycles.\n  '
        '  '
    )
    value = await db.scalar(
        text(
            """
            WITH RECURSIVE ancestors(global_id) AS (
                SELECT CAST(:inviter_global_id AS bigint)
                UNION
                SELECT r.inviter_global_id
                  FROM efhc_core.referral_links r
                  JOIN ancestors a ON r.invitee_global_id = a.global_id
            )
            SELECT
                EXISTS(
                    SELECT 1 FROM ancestors
                     WHERE global_id = :invitee_global_id
                )
                OR NOT EXISTS(
                    SELECT 1 FROM ancestors a
                     WHERE NOT EXISTS(
                         SELECT 1 FROM efhc_core.referral_links r
                          WHERE r.invitee_global_id = a.global_id
                     )
                )
            """
        ),
        {
            "inviter_global_id": int(inviter_global_id),
            "invitee_global_id": int(invitee_global_id),
        },
    )
    return bool(value)


async def has_historical_panel_activation(
    db: AsyncSession,
    *,
    global_id: int,
    as_of: datetime,
) -> bool:
    (
        'Historical Activ, not the current panel state or account '
        'active flag.\n\n    A successful panel activation is durable '
        'history. Archive and protective\n    void do not erase an '
        'activation event. No history rows are changed here.\n    The '
        'buyer row lock serializes this read with the paid activation '
        'path.\n    '
    )
    value = await db.scalar(
        select(Panel.id)
        .where(
            Panel.global_id == int(global_id),
            Panel.activated_at.is_not(None),
            Panel.activated_at <= as_of,
        )
        .limit(1)
    )
    return value is not None


async def insert_referral_link_once(
    db: AsyncSession,
    *,
    inviter_global_id: int,
    invitee_global_id: int,
    created_at: datetime,
) -> bool:
    (
        'Only one invitee edge ever wins; never update or replace an '
        'old edge.\n\n    Only the invitee UNIQUE conflict is a normal '
        'no-op. All other storage\n    failures propagate to the '
        "owner's transaction.\n    "
    )
    stmt = (
        pg_insert(ReferralLink)
        .values(
            inviter_global_id=int(inviter_global_id),
            invitee_global_id=int(invitee_global_id),
            created_at=created_at,
        )
        .on_conflict_do_nothing(
            index_elements=[ReferralLink.invitee_global_id]
        )
        .returning(ReferralLink.id)
    )
    return (await db.scalar(stmt)) is not None


async def get_referral_link_by_invitee(
    db: AsyncSession,
    *,
    invitee_global_id: int,
) -> ReferralLink | None:
    stmt = (
        select(ReferralLink)
        .where(ReferralLink.invitee_global_id == int(invitee_global_id))
        .limit(1)
    )
    return (await db.execute(stmt)).scalars().first()


async def get_referrals_by_inviter(
    db: AsyncSession,
    *,
    inviter_global_id: int,
) -> list[ReferralLink]:
    stmt = (
        select(ReferralLink)
        .where(ReferralLink.inviter_global_id == int(inviter_global_id))
        .order_by(ReferralLink.id.asc())
    )
    return list((await db.execute(stmt)).scalars().all())


@dataclass(frozen=True)
class ReferralActivationResult:
    link: ReferralLink | None
    activated_now: bool


async def activate_referral(
    db: AsyncSession,
    *,
    invitee_global_id: int,
    activation_dt: datetime | None = None,
) -> ReferralActivationResult:
    """Атомарно выполнить единственный ``NULL -> activated_at``."""
    stmt = (
        select(ReferralLink)
        .where(ReferralLink.invitee_global_id == int(invitee_global_id))
        .limit(1)
        .with_for_update()
    )
    link = (await db.execute(stmt)).scalars().first()
    if link is None:
        return ReferralActivationResult(link=None, activated_now=False)
    if link.activated_at is not None:
        return ReferralActivationResult(link=link, activated_now=False)
    link.activated_at = activation_dt or utcnow()
    db.add(link)
    await db.flush()
    return ReferralActivationResult(link=link, activated_now=True)


async def _list_refs_cursor(
    db: AsyncSession,
    *,
    inviter_global_id: int,
    limit: int,
    next_cursor: str | None,
    want_active: bool,
) -> tuple[list[ReferralLink], str | None]:
    safe_limit = max(1, min(int(limit), 200))
    cursor_ts: datetime | None = None
    cursor_gid: int | None = None
    if next_cursor:
        payload = decode_cursor(next_cursor)
        raw_ts = payload.get("invited_at")
        raw_gid = payload.get("invitee_global_id")
        if raw_ts is not None and raw_gid is not None:
            cursor_ts = datetime.fromisoformat(str(raw_ts))
            cursor_gid = int(raw_gid)

    activity_clause = (
        ReferralLink.activated_at.isnot(None)
        if want_active
        else ReferralLink.activated_at.is_(None)
    )
    stmt = select(ReferralLink).where(
        ReferralLink.inviter_global_id == int(inviter_global_id),
        activity_clause,
    )
    if cursor_ts is not None and cursor_gid is not None:
        stmt = stmt.where(
            or_(
                ReferralLink.created_at < cursor_ts,
                and_(
                    ReferralLink.created_at == cursor_ts,
                    ReferralLink.invitee_global_id < cursor_gid,
                ),
            )
        )
    stmt = stmt.order_by(
        ReferralLink.created_at.desc(),
        ReferralLink.invitee_global_id.desc(),
    ).limit(safe_limit + 1)
    items = list((await db.execute(stmt)).scalars().all())
    has_more = len(items) > safe_limit
    items = items[:safe_limit]
    next_value: str | None = None
    if has_more and items:
        last = items[-1]
        next_value = encode_cursor(
            {
                "invited_at": last.created_at.isoformat(),
                "invitee_global_id": int(last.invitee_global_id),
            }
        )
    return items, next_value


async def list_active_refs_cursor(
    db: AsyncSession,
    *,
    inviter_global_id: int,
    limit: int = 50,
    next_cursor: str | None = None,
) -> tuple[list[ReferralLink], str | None]:
    return await _list_refs_cursor(
        db,
        inviter_global_id=int(inviter_global_id),
        limit=int(limit),
        next_cursor=next_cursor,
        want_active=True,
    )


async def list_inactive_refs_cursor(
    db: AsyncSession,
    *,
    inviter_global_id: int,
    limit: int = 50,
    next_cursor: str | None = None,
) -> tuple[list[ReferralLink], str | None]:
    return await _list_refs_cursor(
        db,
        inviter_global_id=int(inviter_global_id),
        limit=int(limit),
        next_cursor=next_cursor,
        want_active=False,
    )


async def count_total_and_active(
    db: AsyncSession,
    *,
    inviter_global_id: int,
) -> tuple[int, int]:
    selector = ReferralLink.inviter_global_id == int(inviter_global_id)
    total_stmt = select(func.count(ReferralLink.id)).where(selector)
    active_stmt = select(func.count(ReferralLink.id)).where(
        selector,
        ReferralLink.activated_at.isnot(None),
    )
    total = int((await db.execute(total_stmt)).scalar_one() or 0)
    active = int((await db.execute(active_stmt)).scalar_one() or 0)
    return total, active


async def add_bonus_record(
    db: AsyncSession,
    *,
    payload: BonusRecordCreate,
) -> ReferralBonusLedger:
    rec = ReferralBonusLedger(
        global_id=int(payload.global_id),
        amount_efhc=d8(payload.amount_efhc),
        kind=str(payload.kind),
        meta=(str(payload.meta) if payload.meta is not None else None),
        created_at=utcnow(),
    )
    db.add(rec)
    await db.flush()
    return rec


async def sum_bonus_for_user(
    db: AsyncSession,
    *,
    global_id: int,
) -> Decimal:
    stmt = select(
        func.coalesce(func.sum(ReferralBonusLedger.amount_efhc), 0)
    ).where(ReferralBonusLedger.global_id == int(global_id))
    value = (await db.execute(stmt)).scalar_one()
    result: Decimal = d8(value)
    return result


async def has_rank_bonus_paid(
    db: AsyncSession,
    *,
    global_id: int,
    rank: int,
) -> bool:
    stmt = select(ReferralBonusLedger.id).where(
        ReferralBonusLedger.global_id == int(global_id),
        ReferralBonusLedger.kind == f"rank:{int(rank)}",
    )
    row = (await db.execute(stmt.limit(1))).scalar_one_or_none()
    return row is not None


async def admin_top_inviters(
    db: AsyncSession,
    *,
    limit: int = 50,
) -> Sequence[object]:
    active_subq = (
        select(
            ReferralLink.inviter_global_id.label("global_id"),
            func.count(ReferralLink.id).label("active_count"),
        )
        .where(ReferralLink.activated_at.isnot(None))
        .group_by(ReferralLink.inviter_global_id)
        .subquery()
    )
    bonus_subq = (
        select(
            EfhcTransferLog.global_id.label("global_id"),
            func.coalesce(
                func.sum(EfhcTransferLog.amount),
                0,
            ).label("bonus_sum"),
        )
        .where(
            EfhcTransferLog.direction == "credit",
            EfhcTransferLog.balance_type == "bonus",
            EfhcTransferLog.reason.in_(
                ["referral_active_unit", "referral_level_bonus"]
            ),
        )
        .group_by(EfhcTransferLog.global_id)
        .subquery()
    )
    stmt = (
        select(
            User.global_id.label("inviter_global_id"),
            User.username,
            func.count(ReferralLink.id).label("total_invited"),
            func.coalesce(
                active_subq.c.active_count,
                0,
            ).label("active_invited"),
            func.coalesce(
                bonus_subq.c.bonus_sum,
                0,
            ).label("total_bonus_efhc"),
        )
        .join(
            ReferralLink,
            ReferralLink.inviter_global_id == User.global_id,
            isouter=True,
        )
        .join(
            active_subq,
            active_subq.c.global_id == User.global_id,
            isouter=True,
        )
        .join(
            bonus_subq,
            bonus_subq.c.global_id == User.global_id,
            isouter=True,
        )
        .group_by(
            User.global_id,
            User.username,
            active_subq.c.active_count,
            bonus_subq.c.bonus_sum,
        )
        .order_by(
            func.coalesce(active_subq.c.active_count, 0).desc(),
            func.coalesce(bonus_subq.c.bonus_sum, 0).desc(),
        )
        .limit(max(1, min(int(limit), 100)))
    )
    return cast(Sequence[object], (await db.execute(stmt)).all())


SQL_LIST_REFERRALS_GLOBAL = """
WITH ref AS (
    SELECT
        rl.invitee_global_id AS ref_global,
        rl.created_at AS invited_at,
        rl.activated_at AS activated_at
    FROM efhc_core.referral_links rl
    WHERE rl.inviter_global_id = :inviter_global_id
),
panel_counts AS (
    SELECT p.global_id, COUNT(p.id)::BIGINT AS panels_count
    FROM efhc_core.panels p
    INNER JOIN ref ON ref.ref_global = p.global_id
    WHERE COALESCE(p.meta ->> 'protectively_voided', 'false') <> 'true'
    GROUP BY p.global_id
)
SELECT
    u.global_id AS child_global_id,
    u.global_id AS global_id,
    u.username,
    u.created_at,
    (ref.activated_at IS NOT NULL) AS is_active,
    COALESCE(u.total_generated_kwh, 0),
    COALESCE(pc.panels_count, 0),
    ref.invited_at,
    ref.activated_at,
    COALESCE(u.meta->>'temporal_energy_enabled','false')='true'
FROM ref
INNER JOIN efhc_core.users u ON u.global_id = ref.ref_global
LEFT JOIN panel_counts pc ON pc.global_id = ref.ref_global
WHERE (
    CAST(:cursor_ts AS TIMESTAMPTZ) IS NULL
    OR (ref.invited_at, u.global_id) < (
        CAST(:cursor_ts AS TIMESTAMPTZ),
        CAST(:cursor_id AS BIGINT)
    )
)
AND (
    (CAST(:want_active AS BOOLEAN) AND ref.activated_at IS NOT NULL)
    OR (
        NOT CAST(:want_active AS BOOLEAN)
        AND ref.activated_at IS NULL
    )
)
ORDER BY ref.invited_at DESC, u.global_id DESC
LIMIT CAST(:fetch_limit AS INTEGER)
"""


async def fetch_referrals_global_rows(
    db: AsyncSession,
    *,
    inviter_global_id: int,
    cursor_ts: datetime | None,
    cursor_id: int | None,
    want_active: bool,
    fetch_limit: int,
):
    rows = await db.execute(
        text(SQL_LIST_REFERRALS_GLOBAL),
        {
            "inviter_global_id": int(inviter_global_id),
            "cursor_ts": cursor_ts,
            "cursor_id": cursor_id,
            "want_active": bool(want_active),
            "fetch_limit": fetch_limit,
        },
    )
    return rows.fetchall()


async def count_total_referrals_for_owner(
    db: AsyncSession,
    inviter_global_id: int,
):
    return await db.scalar(
        select(func.count(ReferralLink.id)).where(
            ReferralLink.inviter_global_id == int(inviter_global_id)
        )
    )


async def count_active_referrals_for_owner(
    db: AsyncSession,
    inviter_global_id: int,
):
    return await db.scalar(
        select(func.count(ReferralLink.id)).where(
            ReferralLink.inviter_global_id == int(inviter_global_id),
            ReferralLink.activated_at.isnot(None),
        )
    )


async def read_user_bonus_balance(
    db: AsyncSession,
    *,
    inviter_global_id: int,
):
    return await db.scalar(
        select(User.bonus_balance)
        .where(User.global_id == int(inviter_global_id))
        .limit(1)
    )


async def sum_referrals_bonus_total_for_owner(
    db: AsyncSession,
    *,
    inviter_global_id: int,
):
    return await db.scalar(
        select(
            func.coalesce(func.sum(EfhcTransferLog.amount), 0)
        ).where(
            EfhcTransferLog.global_id == int(inviter_global_id),
            EfhcTransferLog.direction == "credit",
            EfhcTransferLog.balance_type == "bonus",
            EfhcTransferLog.reason.in_(
                ["referral_active_unit", "referral_level_bonus"]
            ),
        )
    )


async def read_referral_owner_row(
    db: AsyncSession,
    *,
    global_id: int,
):
    return (
        await db.execute(
            select(User.global_id)
            .where(User.global_id == int(global_id))
            .limit(1)
        )
    ).first()


async def admin_summary_rows(
    db: AsyncSession,
    *,
    lim: int,
    after_gid: int | None,
):
    bonus_totals = (
        select(
            EfhcTransferLog.global_id.label("global_id"),
            func.coalesce(func.sum(EfhcTransferLog.amount), 0).label(
                "total_bonus"
            ),
        )
        .where(
            EfhcTransferLog.direction == "credit",
            EfhcTransferLog.balance_type == "bonus",
            EfhcTransferLog.reason.in_(
                ["referral_active_unit", "referral_level_bonus"]
            ),
        )
        .group_by(EfhcTransferLog.global_id)
        .subquery()
    )
    stmt = (
        select(
            ReferralLink.inviter_global_id.label("inviter_global_id"),
            func.count()
            .filter(ReferralLink.activated_at.isnot(None))
            .label("active_count"),
            func.count()
            .filter(ReferralLink.activated_at.is_(None))
            .label("inactive_count"),
            func.max(ReferralLink.created_at).label("last_invited_at"),
            func.coalesce(bonus_totals.c.total_bonus, 0).label(
                "total_bonus"
            ),
        )
        .outerjoin(
            bonus_totals,
            bonus_totals.c.global_id == ReferralLink.inviter_global_id,
        )
        .group_by(
            ReferralLink.inviter_global_id,
            bonus_totals.c.total_bonus,
        )
        .order_by(ReferralLink.inviter_global_id.asc())
        .limit(lim)
    )
    if after_gid is not None:
        stmt = stmt.where(ReferralLink.inviter_global_id > after_gid)
    return (await db.execute(stmt)).mappings().all()


# Persistence primitives; the application service owns retries,
# savepoints,
# reward policy and the root transaction.
async def read_referral_code_owner(db: AsyncSession, gid: int):
    return await db.scalar(
        select(User.global_id).where(User.global_id == gid).limit(1)
    )


async def read_referral_code(db: AsyncSession, gid: int):
    return await db.scalar(
        select(ReferralCode.code)
        .where(ReferralCode.inviter_global_id == gid)
        .limit(1)
    )


async def insert_referral_code(
    db: AsyncSession,
    *,
    code: str,
    inviter_global_id: int,
) -> None:
    db.add(ReferralCode(code=code, inviter_global_id=inviter_global_id))
    await db.flush()


async def insert_provider_identity(
    db: AsyncSession,
    *,
    global_id: int,
    provider: str,
    provider_tenant: str,
    provider_subject: str,
    status: str,
    verified_at: datetime,
    provider_metadata: dict[str, Any],
) -> None:
    db.add(
        UserIdentity(
            global_id=global_id,
            provider=provider,
            provider_tenant=provider_tenant,
            provider_subject=provider_subject,
            status=status,
            is_primary=True,
            is_verified=True,
            verified_at=verified_at,
            provider_metadata=provider_metadata,
        )
    )
    await db.flush()


async def read_verified_identity_id(
    db: AsyncSession,
    *,
    provider: str,
    provider_tenant: str,
    provider_subject: str,
    status: str,
    for_update: bool,
):
    stmt = (
        select(UserIdentity.id)
        .where(
            UserIdentity.provider == provider,
            UserIdentity.provider_tenant == provider_tenant,
            UserIdentity.provider_subject == provider_subject,
            UserIdentity.status == status,
            UserIdentity.is_verified.is_(True),
        )
        .limit(1)
    )
    if for_update:
        stmt = stmt.with_for_update()
    return await db.scalar(stmt)


async def read_verified_telegram_owner_for_update(
    db: AsyncSession,
    *,
    provider_tenant: str,
    provider_subject: str,
) -> int | None:
    (
        'Resolve the Telegram sender to a verified existing canonical '
        'owner.'
    )
    value = await db.scalar(
        select(UserIdentity.global_id)
        .where(
            UserIdentity.provider == "telegram",
            UserIdentity.provider_tenant == provider_tenant,
            UserIdentity.provider_subject == provider_subject,
            UserIdentity.status == "active",
            UserIdentity.is_verified.is_(True),
            UserIdentity.verified_at.is_not(None),
        )
        .limit(1)
        .with_for_update()
    )
    return int(value) if value is not None else None


async def lock_provider_subject(
    db: AsyncSession, provider_subject: int
):
    await db.execute(
        text("SELECT pg_advisory_xact_lock(:provider_subject)"),
        {"provider_subject": provider_subject},
    )


async def lock_referral_reward_slot(db: AsyncSession, *, lock_key: str):
    await db.execute(
        text(
            "SELECT pg_advisory_xact_lock("
            "hashtextextended(:lock_key, 0))"
        ),
        {"lock_key": lock_key},
    )


async def read_active_link_for_update(
    db: AsyncSession,
    *,
    inviter_global_id: int,
    buyer_global_id: int,
):
    return (
        await db.execute(
            select(ReferralLink)
            .where(
                ReferralLink.inviter_global_id == inviter_global_id,
                ReferralLink.invitee_global_id == buyer_global_id,
                ReferralLink.activated_at.isnot(None),
            )
            .with_for_update()
        )
    ).scalar_one_or_none()


async def read_max_reward_slot(
    db: AsyncSession, *, inviter_global_id: int
):
    return await db.scalar(
        select(
            func.coalesce(func.max(ReferralLink.unit_reward_no), 0)
        ).where(ReferralLink.inviter_global_id == inviter_global_id)
    )


async def count_reward_credit_rows(
    db: AsyncSession,
    *,
    inviter_global_id: int,
    reason: str,
):
    return await db.scalar(
        select(func.count(EfhcTransferLog.id)).where(
            EfhcTransferLog.global_id == inviter_global_id,
            EfhcTransferLog.direction == "credit",
            EfhcTransferLog.balance_type == "bonus",
            EfhcTransferLog.reason == reason,
        )
    )


async def assign_reward_slot(
    db: AsyncSession,
    link: ReferralLink,
    reward_no: int,
) -> None:
    link.unit_reward_no = reward_no
    await db.flush()


async def read_existing_reward_key(
    db: AsyncSession,
    *,
    canonical: str,
    historical_keys: Sequence[str],
):
    return await db.scalar(
        select(EfhcTransferLog.idempotency_key)
        .where(
            EfhcTransferLog.idempotency_key.in_(
                [canonical, *historical_keys]
            )
        )
        .order_by(
            (EfhcTransferLog.idempotency_key == canonical).desc(),
            EfhcTransferLog.id.asc(),
        )
        .limit(1)
    )


__all__ = [
    "SQL_LIST_REFERRALS_GLOBAL",
    "fetch_referrals_global_rows",
    "count_total_referrals_for_owner",
    "count_active_referrals_for_owner",
    "read_user_bonus_balance",
    "sum_referrals_bonus_total_for_owner",
    "read_referral_owner_row",
    "admin_summary_rows",
    "ReferralActivationResult",
    "activate_referral",
    "add_bonus_record",
    "admin_top_inviters",
    "count_total_and_active",
    "get_referral_link_by_invitee",
    "get_referrals_by_inviter",
    "has_rank_bonus_paid",
    "list_active_refs_cursor",
    "list_inactive_refs_cursor",
    "sum_bonus_for_user",
]
