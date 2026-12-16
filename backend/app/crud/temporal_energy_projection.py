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


# Both single-panel and owner-batch reads use this exact D8 SQL expression.
_PROJECTION_CTES = """
projection_durations AS (
    SELECT p.*,
           extract(epoch FROM (p.end_at-p.baseline_at))*1000000 AS elapsed_us,
           COALESCE((
               SELECT v.prefix_us + extract(epoch FROM
                   (LEAST(p.end_at,v.vip_until)-v.vip_from))*1000000
               FROM efhc_core.vip_periods v
               WHERE v.global_id=p.global_id AND v.vip_from<=p.end_at
               ORDER BY v.vip_from DESC LIMIT 1
           ),0) - COALESCE((
               SELECT v.prefix_us + extract(epoch FROM
                   (LEAST(p.baseline_at,v.vip_until)-v.vip_from))*1000000
               FROM efhc_core.vip_periods v
               WHERE v.global_id=p.global_id AND v.vip_from<=p.baseline_at
               ORDER BY v.vip_from DESC LIMIT 1
           ),0) AS vip_us
    FROM projection_input p
), projection_amounts AS (
    SELECT d.*, elapsed_us*CAST(:base_units AS numeric)
                  + vip_us*(CAST(:vip_units AS numeric)-CAST(:base_units AS numeric))
                  AS numerator
    FROM projection_durations d
), projection_result AS (
    SELECT a.*,
           baseline_kwh + trunc(numerator/1000000)/100000000 AS kwh,
           mod(numerator,1000000) AS remainder
    FROM projection_amounts a
)
"""


def _rate_params() -> dict[str, str]:
    return {
        "base_units": str(Decimal(get_rate_base_d8()) * 100_000_000),
        "vip_units": str(Decimal(get_rate_vip_d8()) * 100_000_000),
    }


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
    result = await db.execute(text(f"""
WITH projection_input AS (
    SELECT CAST(:gid AS bigint) AS global_id,
           CAST(:baseline AS timestamptz) AS baseline_at,
           CAST(:end AS timestamptz) AS end_at,
           CAST(:baseline_units AS numeric)/100000000 AS baseline_kwh
), {_PROJECTION_CTES}
SELECT kwh,vip_us,remainder,elapsed_us FROM projection_result
    """), {"gid": int(global_id), "baseline": baseline_at, "end": end,
            "baseline_units": str(baseline_kwh * 100_000_000),
            **_rate_params()})
    kwh, vip_us, remainder, elapsed = result.one()
    if not 0 <= vip_us <= elapsed or not 0 <= remainder < 1000000:
        raise ValueError("invalid VIP prefix history")
    return TemporalProjection(Decimal(kwh).quantize(Decimal("0.00000001")),
                              int(vip_us), int(remainder))


@dataclass(frozen=True)
class OwnerGenerationProjection:
    stored_kwh: Decimal
    total_generated_kwh: Decimal
    exchanged_kwh_total: Decimal
    available_kwh: Decimal


_OWNER_PROJECTION_SQL = text(f"""
WITH owner_scope AS (
    SELECT global_id,total_generated_kwh,exchanged_kwh_total
    FROM efhc_core.users
    WHERE global_id=ANY(CAST(:global_ids AS bigint[]))
), panel_scope AS (
    SELECT p.*,
           COALESCE(p.meta->>'protectively_voided','false')='true' AS voided,
           CAST(:as_of AS timestamptz) AS as_of
    FROM efhc_core.panels p JOIN owner_scope u USING(global_id)
), checked_panels AS (
    SELECT p.*,
           CASE
               WHEN voided THEN generated_kwh=0
               WHEN NOT is_active AND NOT is_archived THEN generated_kwh=0
               WHEN activated_at IS NULL OR expires_at IS NULL
                    OR last_generated_at IS NULL THEN false
               WHEN expires_at<=activated_at
                    OR last_generated_at<activated_at
                    OR last_generated_at>expires_at
                    OR last_generated_at>as_of THEN false
               WHEN NOT is_active AND last_generated_at<expires_at THEN false
               ELSE true
           END AS baseline_valid
    FROM panel_scope p
), panel_totals AS (
    SELECT global_id, sum(generated_kwh) AS stored_panel_kwh,
           bool_and(baseline_valid) AS valid
    FROM checked_panels GROUP BY global_id
), projection_input AS (
    SELECT id,global_id,last_generated_at AS baseline_at,
           generated_kwh AS baseline_kwh, LEAST(as_of,expires_at) AS end_at
    FROM checked_panels
    WHERE baseline_valid AND NOT voided AND is_active
), {_PROJECTION_CTES}, projected_tail AS (
    SELECT global_id,sum(kwh-baseline_kwh) AS additional_kwh,
           bool_and(vip_us>=0 AND vip_us<=elapsed_us
                    AND remainder>=0 AND remainder<1000000) AS valid
    FROM projection_result GROUP BY global_id
)
SELECT u.global_id,u.total_generated_kwh,u.exchanged_kwh_total,
       COALESCE(t.additional_kwh,0) AS additional_kwh,
       COALESCE(p.valid,true) AND COALESCE(t.valid,true)
         AND u.total_generated_kwh=COALESCE(p.stored_panel_kwh,0)
         AND u.exchanged_kwh_total<=u.total_generated_kwh AS valid
FROM owner_scope u
LEFT JOIN panel_totals p USING(global_id)
LEFT JOIN projected_tail t USING(global_id)
ORDER BY u.global_id
""")


async def project_owner_generation(
    db: AsyncSession, *, global_ids: list[int], as_of: datetime,
) -> dict[int, OwnerGenerationProjection]:
    """One read-only batch of candidate lifetime totals from existing checkpoints.

    This is a prospective shadow read, not authorization to change a legacy
    checkpoint or spend funds. Caller must qualify historical cutover and
    late evidence before making it authoritative. A missing or inconsistent
    operational baseline fails closed rather than inventing energy.
    """
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("aware generation boundary required")
    ids = sorted(set(int(gid) for gid in global_ids))
    if not ids:
        return {}
    if len(ids) > 1000 or any(gid <= 0 for gid in ids):
        raise ValueError("invalid generation owner batch")
    result = await db.execute(_OWNER_PROJECTION_SQL, {
        "global_ids": ids, "as_of": as_of, **_rate_params(),
    })
    projections: dict[int, OwnerGenerationProjection] = {}
    for gid, stored, exchanged, additional, valid in result:
        if not valid or additional < 0:
            raise ValueError(f"unqualified generation baseline for owner {gid}")
        total = Decimal(stored) + Decimal(additional)
        projections[int(gid)] = OwnerGenerationProjection(
            Decimal(stored), total, Decimal(exchanged), total - Decimal(exchanged),
        )
    if set(projections) != set(ids):
        raise ValueError("unknown generation owner")
    return projections
