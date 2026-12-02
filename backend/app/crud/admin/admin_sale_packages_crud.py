from __future__ import annotations

from typing import Any
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text


async def list_sale_packages(db: AsyncSession):
    return await db.execute(text(
        "SELECT id, title, asset, "
        "price_asset_d8::numeric, efhc_amount_d8::numeric, "
        "COALESCE(is_active, TRUE) AS is_active "
        "FROM efhc_admin.efhc_sale_packages "
        "ORDER BY id ASC"
    ))


async def create_sale_package(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(text(
        "\n".join(
            [
                "INSERT INTO efhc_admin.efhc_sale_packages (",
                "  title, asset, price_asset_d8, efhc_amount_d8,",
                "  is_active, created_at, updated_at",
                ")",
                "VALUES (",
                "  :title, :asset, :price, :efhc,",
                "  TRUE, :now, :now",
                ")",
                "RETURNING id",
            ]
        )
    ), params)


async def toggle_sale_package(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(text(
        "\n".join(
            [
                "UPDATE efhc_admin.efhc_sale_packages",
                "   SET is_active = NOT COALESCE(is_active, TRUE),",
                "       updated_at = :now",
                " WHERE id = :pid",
                " RETURNING id, title, asset,",
                "   price_asset_d8::numeric, efhc_amount_d8::numeric,",
                "   COALESCE(is_active, TRUE) AS is_active",
            ]
        )
    ), params)


async def update_sale_package(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(text(
        "\n".join(
            [
                "UPDATE efhc_admin.efhc_sale_packages",
                "   SET title = :title,",
                "       asset = :asset,",
                "       price_asset_d8 = :price,",
                "       efhc_amount_d8 = :efhc,",
                "       updated_at = :now",
                " WHERE id = :pid",
                " RETURNING id, title, asset,",
                "   price_asset_d8::numeric, efhc_amount_d8::numeric,",
                "   COALESCE(is_active, TRUE) AS is_active",
            ]
        )
    ), params)
