from __future__ import annotations

from typing import Any

from app.crud.admin import admin_referral_scope_crud as crud
from app.deps import d8, decode_cursor_or_400
from app.utils.cursor_codec import encode_cursor
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession


def _normalize_selected_global_id(value: str | int) -> int:
    raw = str(value).strip()
    if (
        len(raw) != 10
        or not raw.isascii()
        or not raw.isdigit()
        or raw == "0000000000"
    ):
        raise HTTPException(
            status_code=400,
            detail="Global ID должен содержать ровно 10 цифр",
        )
    return int(raw)


async def selected_referral_summary(
    db: AsyncSession,
    *,
    global_id: str | int,
) -> dict[str, Any]:
    (
        'Return zero or one exact-owner summary row without all-user '
        'fallback.'
    )

    owner = _normalize_selected_global_id(global_id)
    row = await crud.read_summary_stats(db, owner=owner)
    active_count = int(row.active_count or 0)
    inactive_count = int(row.inactive_count or 0)
    if active_count + inactive_count == 0:
        return {"items": [], "next_after": None}

    total_bonus = await crud.read_total_bonus(db, owner=owner)
    return {
        "items": [
            {
                "inviter_global_id": f"{owner:010d}",
                "active_count": active_count,
                "inactive_count": inactive_count,
                "total_bonus_efhc": str(d8(total_bonus)),
                "last_invited_at": row.last_invited_at,
            }
        ],
        "next_after": None,
    }


async def selected_referral_logs(
    db: AsyncSession,
    *,
    global_id: str | int,
    limit: int = 50,
    cursor: str | None = None,
) -> dict[str, Any]:
    (
        'Return detailed referral rows belonging only to one selected '
        'inviter.'
    )

    owner = _normalize_selected_global_id(global_id)
    row_limit = max(1, min(200, int(limit)))
    after_id: int | None = None
    if cursor:
        payload = decode_cursor_or_400(cursor)
        raw_after_id = payload.get("after_id")
        if raw_after_id is None:
            raise HTTPException(
                status_code=400,
                detail="cursor payload missing after_id",
            )
        try:
            after_id = int(raw_after_id)
        except (TypeError, ValueError) as exc:
            raise HTTPException(
                status_code=400,
                detail="cursor payload invalid after_id",
            ) from exc

    rows = await crud.read_logs(
        db, owner=owner, after_id=after_id, row_limit=row_limit
    )

    has_more = len(rows) > row_limit
    selected = rows[:row_limit]
    next_cursor = (
        encode_cursor({"after_id": int(selected[-1].id)})
        if has_more and selected
        else None
    )

    items: list[dict[str, Any]] = []
    for row in selected:
        items.append(
            {
                "inviter_global_id": f"{owner:010d}",
                "invitee_global_id":
                    f"{int(row.invitee_global_id):010d}",
                "status": (
                    "active"
                    if row.activated_at is not None
                    else "inactive"
                ),
                "invited_at": row.created_at.isoformat(),
                "activated_at": (
                    row.activated_at.isoformat()
                    if row.activated_at is not None
                    else None
                ),
                "reward_recorded": row.unit_reward_no is not None,
            }
        )

    return {
        "global_id": f"{owner:010d}",
        "items": items,
        "next_cursor": next_cursor,
    }
