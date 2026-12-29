(
    'Bot account and receipt use cases; authoritative webhook owns '
    'root transaction.'
)

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from app.core.system_locks import get_rate_base_d8, get_rate_vip_d8
from app.crud import telegram_update_crud, user_crud
from app.deps import d8
from app.models.user_models import User
from sqlalchemy.ext.asyncio import AsyncSession


async def get_user_by_telegram_subject(
    db: AsyncSession, *, tg_id: int
) -> User | None:
    return await user_crud.get_user_by_telegram_subject(db, tg_id=tg_id)


async def record_update_receipt(
    db: AsyncSession, *, update_id: int, received_at: datetime
) -> None:
    # Optional legacy receipt table must not abort the authoritative
    # webhook transaction.
    # Duplicate authorization is still handled by
    # process_verified_update.
    async with db.begin_nested():
        await telegram_update_crud.insert_update_receipt(
            db, update_id=update_id, received_at=received_at
        )


def panel_generation_rate(
    active_count: int, *, is_vip: bool
) -> Decimal:
    (
        'Read-only aggregate rate using the same canonical rates as '
        'energy_service.'
    )
    rate = get_rate_vip_d8() if is_vip else get_rate_base_d8()
    return d8(int(active_count) * rate)
