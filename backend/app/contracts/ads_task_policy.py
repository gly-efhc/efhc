"""Shared read and reward policy for an advertising task."""
from __future__ import annotations

from typing import Any


def task_ads_meta(meta: dict[str, Any] | None) -> dict[str, Any]:
    raw = dict(meta or {})
    nested = raw.get("ads")
    if isinstance(nested, dict):
        return dict(nested)
    # bounded compatibility: старые записи могли хранить ADS-поля top-level.
    return {
        key: raw[key]
        for key in (
            "primary_provider", "daily_limit", "fallback_enabled", "required_format",
            "placement", "provider_placement", "starts_at", "ends_at",
        )
        if key in raw
    }


def ad_daily_limit(ads: dict[str, Any]) -> int:
    try:
        return min(20, max(1, int(ads.get("daily_limit", 10))))
    except (TypeError, ValueError, OverflowError):
        return 10
