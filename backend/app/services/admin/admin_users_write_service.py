from __future__ import annotations

from app.crud.admin import admin_users_write_crud as crud
from app.identity.types import parse_global_id
from app.schemas.admin.admin_users_api_schemas import UserDetail
from app.services import wallets_service
from app.services.admin.admin_logging import AdminLogger
from app.services.admin.admin_users_read_service import get_user_detail
from sqlalchemy.ext.asyncio import AsyncSession


class AdminUserNotFound(LookupError):
    pass


async def set_user_active(
    db: AsyncSession,
    *,
    global_id: str,
    is_active: bool,
    actor_global_id: int,
    idem: str,
) -> UserDetail:
    if not await crud.set_active(
        db, global_id=global_id, is_active=is_active
    ):
        raise AdminUserNotFound("user not found")
    if not is_active:
        await crud.revoke_sessions(db, global_id=global_id)
    await AdminLogger.write(
        db,
        actor_global_id=actor_global_id,
        action="set_active",
        entity="user",
        entity_id=int(global_id),
        details=f"is_active={is_active}; idem={idem}",
    )
    await db.commit()

    detail = await get_user_detail(db, global_id=global_id)
    if detail is None:
        raise AdminUserNotFound("user not found")
    return detail


async def reset_user_wallet(
    db: AsyncSession, *, global_id: str, actor_global_id: int, idem: str
) -> None:
    global_id_text = str(parse_global_id(global_id))
    stored_global_id = await crud.read_existing_global_id(
        db, global_id_text=global_id_text
    )
    if stored_global_id is None:
        raise AdminUserNotFound("user not found")

    bindings_reset = await wallets_service.admin_reset_wallet_bindings(
        db,
        global_id=global_id_text,
    )

    await AdminLogger.write(
        db,
        actor_global_id=actor_global_id,
        action="reset_wallet",
        entity="user",
        entity_id=int(global_id),
        details=(
            f"wallet_bindings_deactivated={bindings_reset}; idem={idem}"
        ),
    )
    await db.commit()
    return None
