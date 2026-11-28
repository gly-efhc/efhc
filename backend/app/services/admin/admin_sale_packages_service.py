# backend/app/services/admin/admin_sale_packages_service.py
# =====================================================================
# Назначение:
# Админ-управление EFHC sale packages (pricing для deposit_efhc).
# =====================================================================

from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.deps import d8
from app.lib.time import utcnow
from app.crud.admin import admin_sale_packages_crud as crud
from sqlalchemy.ext.asyncio import AsyncSession


async def list_packages(db: AsyncSession) -> list[dict[str, Any]]:
    rows = (await crud.list_sale_packages(db)).mappings().all()
    out: list[dict[str, Any]] = []
    for r in rows:
        out.append(
            {
                "id": int(r["id"]),
                "title": str(r["title"] or ""),
                "asset": str(r["asset"] or "TON"),
                "price_asset_d8": str(r["price_asset_d8"]),
                "efhc_amount_d8": str(r["efhc_amount_d8"]),
                "is_active": bool(r["is_active"]),
            }
        )
    return out


async def create_package(
    db: AsyncSession,
    *,
    title: str,
    asset: str,
    price_asset_d8: str,
    efhc_amount_d8: str,
    idempotency_key: str,
) -> dict[str, Any]:
    if not idempotency_key:
        raise ValueError("IDEMPOTENCY_REQUIRED")
    now = utcnow()
    price = d8(Decimal(str(price_asset_d8)))
    efhc = d8(Decimal(str(efhc_amount_d8)))

    r = await crud.create_sale_package(db,
        {
            "title": str(title),
            "asset": str(asset).upper(),
            "price": price,
            "efhc": efhc,
            "now": now,
        },
    )
    new_id = int(r.scalar() or 0)
    await db.commit()
    return {
        "id": new_id,
        "title": str(title),
        "asset": str(asset).upper(),
        "price_asset_d8": str(price),
        "efhc_amount_d8": str(efhc),
        "is_active": True,
    }


async def toggle_package(
    db: AsyncSession,
    *,
    package_id: int,
) -> dict[str, Any]:
    now = utcnow()
    row = await crud.toggle_sale_package(db, {"pid": int(package_id), "now": now})
    r = row.mappings().first()
    if not r:
        raise ValueError("PACKAGE_NOT_FOUND")
    await db.commit()
    return {
        "id": int(r["id"]),
        "title": str(r["title"] or ""),
        "asset": str(r["asset"] or "TON"),
        "price_asset_d8": str(r["price_asset_d8"]),
        "efhc_amount_d8": str(r["efhc_amount_d8"]),
        "is_active": bool(r["is_active"]),
    }


async def update_package(
    db: AsyncSession,
    *,
    package_id: int,
    title: str,
    asset: str,
    price_asset_d8: str,
    efhc_amount_d8: str,
) -> dict[str, Any]:
    now = utcnow()
    price = d8(Decimal(str(price_asset_d8)))
    efhc = d8(Decimal(str(efhc_amount_d8)))
    row = (
        (
            await crud.update_sale_package(db,
                {
                    "pid": int(package_id),
                    "title": str(title),
                    "asset": str(asset).upper(),
                    "price": price,
                    "efhc": efhc,
                    "now": now,
                },
            )
        )
        .mappings()
        .first()
    )
    if not row:
        raise ValueError("PACKAGE_NOT_FOUND")
    await db.commit()
    return {
        "id": int(row["id"]),
        "title": str(row["title"] or ""),
        "asset": str(row["asset"] or "USDT"),
        "price_asset_d8": str(row["price_asset_d8"]),
        "efhc_amount_d8": str(row["efhc_amount_d8"]),
        "is_active": bool(row["is_active"]),
    }
