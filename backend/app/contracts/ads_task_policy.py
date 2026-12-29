"""Shared read and reward policy for an advertising task."""

from __future__ import annotations

from typing import Any

from app.core.errors_core import EFHCError


def task_ads_meta(meta: dict[str, Any] | None) -> dict[str, Any]:
    raw = dict(meta or {})
    nested = raw.get("ads")
    if isinstance(nested, dict):
        return dict(nested)
    # bounded compatibility: старые записи могли хранить ADS-поля
    # top-level.
    return {
        key: raw[key]
        for key in (
            "primary_provider",
            "daily_limit",
            "fallback_enabled",
            "required_format",
            "placement",
            "provider_placement",
        )
        if key in raw
    }


def ad_daily_limit(ads: dict[str, Any]) -> int:
    try:
        return min(100, max(1, int(ads.get("daily_limit", 10))))
    except (TypeError, ValueError, OverflowError):
        return 10


class AdTaskActivationError(EFHCError):
    def __init__(self) -> None:
        super().__init__(
            code="ad_task_activation",
            message="Assigned advertising provider is not ready",
            http_status=409,
            details={"reason": "ad_task_provider_not_ready"},
        )
