"""Exact indexed projection of proven VIP duration for prospective panels.

Existing financial baselines are supplied by the qualified cutover caller,
not inferred from a current flag or from observation timestamps. A projection
is read-only. Late qualified VIP evidence can increase the cumulative
projection without re-rounding earlier checkpoints.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.system_locks import get_rate_base_d8, get_rate_vip_d8


@dataclass(frozen=True)
class TemporalProjection:
    generated_kwh: Decimal
    vip_microseconds: int
    remainder: int


async def project_temporal_panel(
    db: AsyncSession, *, global_id: int, baseline_at: datetime,
    baseline_kwh: Decimal, expires_at: datetime, as_of: datetime,
) -> TemporalProjection:
    """Two indexed prefix lookups, exact microseconds and one D8 truncation.

    An earlier pending interval is not assigned a VIP bonus. Its BASE
    energy is included; once proven, it can extend the cumulative amount.
    Never use this to reconstruct a protected historical baseline.
    """
    for value in (baseline_at, expires_at, as_of):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("aware temporal baseline required")
    if (not isinstance(baseline_kwh, Decimal) or not baseline_kwh.is_finite()
            or baseline_kwh < 0 or baseline_kwh * 100_000_000
            != (baseline_kwh * 100_000_000).to_integral_value()):
        raise ValueError("nonnegative exact D8 baseline required")
    if expires_at < baseline_at or as_of < baseline_at:
        raise ValueError("projection precedes qualified panel baseline")
    end = min(as_of, expires_at)
    result = await db.execute(text("""
        WITH endpoints AS (
            SELECT CAST(:baseline AS timestamptz) AS left_at,
                   CAST(:end AS timestamptz) AS right_at
        ), duration AS (
            SELECT extract(epoch FROM (right_at-left_at))*1000000 AS elapsed_us,
                COALESCE((
                    SELECT prefix_us + extract(epoch FROM
                        (LEAST(e.right_at, v.vip_until)-v.vip_from))*1000000
                    FROM efhc_core.vip_periods v
                    WHERE v.global_id=:gid AND v.vip_from<=e.right_at
                    ORDER BY v.vip_from DESC LIMIT 1
                ),0) - COALESCE((
                    SELECT prefix_us + extract(epoch FROM
                        (LEAST(e.left_at, v.vip_until)-v.vip_from))*1000000
                    FROM efhc_core.vip_periods v
                    WHERE v.global_id=:gid AND v.vip_from<=e.left_at
                    ORDER BY v.vip_from DESC LIMIT 1
                ),0) AS vip_us
            FROM endpoints e
        ), amounts AS (
            SELECT elapsed_us, vip_us,
                   CAST(:baseline_units AS numeric)*1000000
                   + elapsed_us*CAST(:base_units AS numeric)
                   + vip_us*(CAST(:vip_units AS numeric)-CAST(:base_units AS numeric))
                   AS numerator
            FROM duration
        )
        SELECT trunc(numerator/1000000) / 100000000 AS kwh,
               vip_us, mod(numerator,1000000) AS remainder,
               elapsed_us
        FROM amounts
    """), {"gid": int(global_id), "baseline": baseline_at, "end": end,
            "baseline_units": str(baseline_kwh * 100_000_000),
            "base_units": str(Decimal(get_rate_base_d8()) * 100_000_000),
            "vip_units": str(Decimal(get_rate_vip_d8()) * 100_000_000)})
    kwh, vip_us, remainder, elapsed = result.one()
    if not 0 <= vip_us <= elapsed or not 0 <= remainder < 1000000:
        raise ValueError("invalid VIP prefix history")
    return TemporalProjection(Decimal(kwh).quantize(Decimal("0.00000001")),
                              int(vip_us), int(remainder))
