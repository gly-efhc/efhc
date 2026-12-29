"""Ежедневный адаптер канонического сервиса финансовой ретенции."""

from __future__ import annotations

from typing import Any

from app.services.financial_retention_service import (
    run_serialized_financial_retention,
)


async def run_once() -> dict[str, Any]:
    """Делегировать один ограниченный проход владельцу use case."""
    return await run_serialized_financial_retention()


__all__ = ["run_once"]
