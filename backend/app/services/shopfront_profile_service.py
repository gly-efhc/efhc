from __future__ import annotations

from app.crud.shopfront_profile_crud import read_latest_withdraw
from app.crud.user_crud import read_user_profile_row
from app.deps import d8
from app.identity.types import global_id_to_database, parse_global_id
from sqlalchemy.ext.asyncio import AsyncSession


async def get_latest_withdraw(db: AsyncSession, *, global_id: str):
    return await read_latest_withdraw(db, global_id=global_id)


async def read_shop_profile_account(
    db: AsyncSession, *, global_id: str
) -> dict[str, str | None]:
    (
        "Only the already scoped owner's display name and exact D8 "
        'balances.'
    )
    rec = await read_user_profile_row(
        db, global_id=global_id_to_database(parse_global_id(global_id))
    )
    if not rec:
        return {
            "username": None,
            "main_balance": None,
            "bonus_balance": None,
        }
    return {
        "username": str(rec[1]) if rec[1] is not None else None,
        "main_balance": format(d8(rec[3]), "f"),
        "bonus_balance": format(d8(rec[4]), "f"),
    }
