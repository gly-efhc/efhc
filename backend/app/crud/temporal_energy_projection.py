(
    'Exact indexed projection of proven VIP duration for prospective '
    'panels.\n\nExisting financial baselines are supplied by the '
    'qualified cutover caller,\nnot inferred from a current flag or '
    'from observation timestamps. A projection\nis read-only. Late '
    'qualified VIP evidence can increase the cumulative\nprojection '
    'without re-rounding earlier checkpoints.\n'
)

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from app.core.system_locks import get_rate_base_d8, get_rate_vip_d8
from app.domain.temporal_energy import (
    MAX_VIP_LEVEL,
    VIP_CAPACITY_CUTOVER_KEY,
    VIP_PANELS_PER_NFT,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# Both single-panel and owner-batch reads use this exact D8 SQL
# expression.
# Counted coverage subtracts only the post-cutover portion for which at
# least K earlier-activated panels were still active. Earlier lifecycles
# can only leave the queue during this panel's lifetime. Materialize
# their
# descending expiry/deactivation times once per affected panel; the Kth
# latest end is the instant the panel becomes eligible at tier K.
_CAPACITY_CTES = (
    '\ncapacity_cutover AS MATERIALIZED (\n    SELECT COALESCE(\n      '
    '  (SELECT CAST(value AS timestamptz) FROM efhc_core.app_settings\n'
    "         WHERE key=:capacity_cutover_key),CAST('infinity' AS "
    'timestamptz)\n    ) AS at\n), vip_owners AS MATERIALIZED (\n    '
    'SELECT DISTINCT v.global_id FROM efhc_core.vip_periods v\n    '
    'JOIN owner_scope u USING(global_id)\n), capacity_candidates AS '
    'MATERIALIZED (\n    SELECT p.global_id FROM panel_scope p\n    '
    'JOIN vip_owners vo USING(global_id)\n    CROSS JOIN '
    'capacity_cutover c\n    WHERE EXISTS (SELECT 1 FROM '
    'efhc_core.vip_periods v\n                  WHERE '
    'v.global_id=p.global_id AND v.vip_until>c.at)\n    GROUP BY '
    'p.global_id\n    HAVING count(*)+sum(jsonb_array_length(\n        '
    "COALESCE(p.meta->'protective_events','[]'::jsonb)))>CAST(:vip_pane"
    'ls_per_nft AS integer)\n), capacity_lifecycles AS MATERIALIZED (\n'
    '    SELECT p.global_id,p.id,p.activated_at AS '
    'start_at,p.expires_at AS end_at\n    FROM panel_scope p JOIN '
    'capacity_candidates cc USING(global_id)\n    WHERE NOT p.voided '
    'AND (p.is_active OR p.is_archived)\n      AND '
    'p.expires_at>p.activated_at\n      AND p.expires_at>(SELECT at '
    'FROM capacity_cutover)\n    UNION ALL\n    SELECT '
    "p.global_id,p.id,\n        CAST(e->'previous_lifecycle'->>'activat"
    "ed_at' AS timestamptz),\n        "
    "LEAST(CAST(e->'previous_lifecycle'->>'expires_at' AS "
    "timestamptz),\n              CAST(e->>'at' AS timestamptz))\n    "
    'FROM panel_scope p JOIN capacity_candidates cc USING(global_id)\n '
    '   CROSS JOIN LATERAL jsonb_array_elements(\n        '
    "COALESCE(p.meta->'protective_events','[]'::jsonb)) AS ev(e)\n    "
    "WHERE e->>'op'='protective_deactivate'\n      AND "
    "(COALESCE(e->'previous_lifecycle'->>'is_active','false')='true'\n "
    "          OR COALESCE(e->'previous_lifecycle'->>'is_archived','fal"
    "se')='true')\n      AND LEAST(CAST(e->'previous_lifecycle'->>'expi"
    "res_at' AS timestamptz),\n                CAST(e->>'at' AS "
    "timestamptz))>\n          CAST(e->'previous_lifecycle'->>'activate"
    "d_at' AS timestamptz)\n      AND "
    "LEAST(CAST(e->'previous_lifecycle'->>'expires_at' AS "
    "timestamptz),\n                CAST(e->>'at' AS "
    'timestamptz))>(SELECT at FROM capacity_cutover)\n), '
    'capacity_events AS (\n    SELECT '
    'global_id,GREATEST(start_at,(SELECT at FROM capacity_cutover)) AS '
    'at,1 AS delta\n    FROM capacity_lifecycles\n    UNION ALL\n    '
    'SELECT global_id,end_at,-1 FROM capacity_lifecycles\n), '
    'capacity_running AS (\n    SELECT global_id,sum(sum(delta)) OVER '
    '(PARTITION BY global_id ORDER BY at) AS active\n    FROM '
    'capacity_events GROUP BY global_id,at\n), capacity_owners AS '
    'MATERIALIZED (\n    SELECT global_id FROM capacity_running GROUP '
    'BY global_id\n    HAVING max(active)>CAST(:vip_panels_per_nft AS '
    'integer)\n), capacity_lifecycle_groups AS MATERIALIZED (\n    '
    'SELECT l.global_id,\n           array_agg(l.id ORDER BY '
    'l.start_at,l.id,l.end_at) AS ids,\n           '
    'array_agg(l.start_at ORDER BY l.start_at,l.id,l.end_at) AS '
    'starts,\n           array_agg(l.end_at ORDER BY '
    'l.start_at,l.id,l.end_at) AS ends\n    FROM capacity_lifecycles l '
    'JOIN capacity_owners co USING(global_id)\n    GROUP BY '
    'l.global_id\n)\n'
)

_PROJECTION_CTES = (
    _CAPACITY_CTES
    + (
        ',\nprojection_durations AS (\n    SELECT p.*,\n           '
        'extract(epoch FROM (p.end_at-p.baseline_at))*1000000 AS '
        'elapsed_us,\n           CASE WHEN vo.global_id IS NULL THEN 0 '
        'ELSE COALESCE((\n               SELECT v.prefix_us + '
        'extract(epoch FROM\n                   '
        '(LEAST(p.end_at,v.vip_until)-v.vip_from))*1000000\n           '
        '    FROM efhc_core.vip_periods v\n               WHERE '
        'v.global_id=p.global_id AND v.vip_from<=p.end_at\n            '
        '   ORDER BY v.vip_from DESC LIMIT 1\n           ),0) - '
        'COALESCE((\n               SELECT v.prefix_us + extract(epoch '
        'FROM\n                   (LEAST(p.baseline_at,v.vip_until)-v.v'
        'ip_from))*1000000\n               FROM efhc_core.vip_periods '
        'v\n               WHERE v.global_id=p.global_id AND '
        'v.vip_from<=p.baseline_at\n               ORDER BY v.vip_from '
        'DESC LIMIT 1\n           ),0) - CASE WHEN co.global_id IS '
        'NULL OR p.end_at<=c.at THEN 0\n           ELSE COALESCE((\n   '
        '            SELECT sum(GREATEST(0,extract(epoch FROM (\n      '
        '             LEAST(p.end_at,v.vip_until,\n                    '
        '   earlier.ends[CAST(:vip_panels_per_nft AS integer)*\n       '
        '                    LEAST(COALESCE(v.nft_count,1),CAST(:max_vi'
        'p_level AS integer))])\n                   - '
        'GREATEST(p.baseline_at,v.vip_from,c.at)\n               '
        '))*1000000))\n               FROM efhc_core.vip_periods v\n   '
        '            WHERE v.global_id=p.global_id AND '
        'v.vip_from<p.end_at\n                 AND '
        'v.vip_until>GREATEST(p.baseline_at,c.at)\n                 '
        'AND earlier.ends[CAST(:vip_panels_per_nft AS integer)*\n      '
        '               LEAST(COALESCE(v.nft_count,1),CAST(:max_vip_lev'
        'el AS integer))]\n                     IS NOT NULL\n          '
        ' ),0) END END AS vip_us\n    FROM projection_input p\n    '
        'CROSS JOIN capacity_cutover c\n    LEFT JOIN vip_owners vo '
        'USING(global_id)\n    LEFT JOIN capacity_owners co '
        'USING(global_id)\n    LEFT JOIN capacity_lifecycle_groups '
        'life USING(global_id)\n    LEFT JOIN LATERAL (\n        '
        'SELECT array_agg(l.end_at ORDER BY l.end_at DESC) AS ends\n   '
        '     FROM unnest(life.ids,life.starts,life.ends) AS '
        'l(id,start_at,end_at)\n        WHERE co.global_id IS NOT NULL '
        'AND p.end_at>c.at\n          AND '
        '(l.start_at,l.id)<(p.activated_at,p.id)\n          AND '
        'l.end_at>GREATEST(p.baseline_at,c.at)\n    ) earlier ON true\n'
        '), projection_amounts AS (\n    SELECT d.*, '
        'elapsed_us*CAST(:base_units AS numeric)\n                  + '
        'vip_us*(CAST(:vip_units AS numeric)-CAST(:base_units AS '
        'numeric))\n                  AS numerator\n    FROM '
        'projection_durations d\n), projection_result AS (\n    SELECT '
        'a.*,\n           baseline_kwh + '
        'trunc(numerator/1000000)/100000000 AS kwh,\n           '
        'mod(numerator,1000000) AS remainder\n    FROM '
        'projection_amounts a\n)\n'
    )
)


def _rate_params() -> dict[str, str | int]:
    return {
        "base_units": str(Decimal(get_rate_base_d8()) * 100_000_000),
        "vip_units": str(Decimal(get_rate_vip_d8()) * 100_000_000),
        "vip_panels_per_nft": VIP_PANELS_PER_NFT,
        "max_vip_level": MAX_VIP_LEVEL,
        "capacity_cutover_key": VIP_CAPACITY_CUTOVER_KEY,
    }


@dataclass(frozen=True)
class TemporalProjection:
    generated_kwh: Decimal
    vip_microseconds: int
    remainder: int


async def project_temporal_panel(
    db: AsyncSession,
    *,
    global_id: int,
    baseline_at: datetime,
    baseline_kwh: Decimal,
    expires_at: datetime,
    as_of: datetime,
    panel_id: int | None = None,
) -> TemporalProjection:
    (
        'Exact microseconds and one D8 truncation, with real panel '
        'identity.\n\n    The historical reference helper may omit '
        'panel_id for an account with no\n    competing lifecycles; an '
        'ambiguous new-capacity projection fails closed.\n\n    An '
        'earlier pending interval is not assigned a VIP bonus. Its '
        'BASE\n    energy is included; once proven, it can extend the '
        'cumulative amount.\n    Never use this to reconstruct a '
        'protected historical baseline.\n    '
    )
    for value in (baseline_at, expires_at, as_of):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("aware temporal baseline required")
    if (
        not isinstance(baseline_kwh, Decimal)
        or not baseline_kwh.is_finite()
        or baseline_kwh < 0
        or baseline_kwh * 100_000_000
        != (baseline_kwh * 100_000_000).to_integral_value()
    ):
        raise ValueError("nonnegative exact D8 baseline required")
    if expires_at < baseline_at or as_of < baseline_at:
        raise ValueError("projection precedes qualified panel baseline")
    end = min(as_of, expires_at)
    result = await db.execute(
        text(
            '\n'
            'WITH '
            f"""{
                _TEMPORAL_SETTLEMENT_CTES.split(
                    ", projection_input AS (", 1
                )[0]
            }"""
            ', projection_input AS (\n'
            '    SELECT CAST(:gid AS bigint) AS global_id,\n'
            '           COALESCE(CAST(:panel_id AS '
            'bigint),9223372036854775807) AS id,\n'
            '           COALESCE((SELECT activated_at FROM '
            'panel_scope\n'
            '                     WHERE id=CAST(:panel_id AS '
            'bigint)),\n'
            '                    CAST(:baseline AS timestamptz)) AS '
            'activated_at,\n'
            '           CAST(:baseline AS timestamptz) AS '
            'baseline_at,\n'
            '           CAST(:end AS timestamptz) AS end_at,\n'
            '           CAST(:baseline_units AS numeric)/100000000 AS '
            'baseline_kwh\n'
            '), '
            f"""{_PROJECTION_CTES}"""
            '\n'
            'SELECT kwh,vip_us,remainder,elapsed_us,\n'
            '       CASE WHEN CAST(:panel_id AS bigint) IS NOT NULL '
            'THEN EXISTS (\n'
            '           SELECT 1 FROM checked_panels WHERE '
            'id=CAST(:panel_id AS bigint)\n'
            '             AND baseline_valid AND NOT voided\n'
            '             AND activated_at<=CAST(:baseline AS '
            'timestamptz)\n'
            '             AND expires_at=CAST(:expires AS '
            'timestamptz)\n'
            '       ) ELSE NOT EXISTS (SELECT 1 FROM capacity_owners) '
            'END AS identity_valid\n'
            'FROM projection_result\n'
            '    '
        ),
        {
            "gid": int(global_id),
            "global_ids": [int(global_id)],
            "panel_id": panel_id,
            "baseline": baseline_at,
            "end": end,
            "as_of": as_of,
            "expires": expires_at,
            "baseline_units": str(baseline_kwh * 100_000_000),
            **_rate_params(),
        },
    )
    kwh, vip_us, remainder, elapsed, identity_valid = result.one()
    if not identity_valid:
        raise ValueError(
            "qualified panel identity required for VIP capacity"
        )
    if not 0 <= vip_us <= elapsed or not 0 <= remainder < 1000000:
        raise ValueError("invalid VIP prefix history")
    return TemporalProjection(
        Decimal(kwh).quantize(Decimal("0.00000001")),
        int(vip_us),
        int(remainder),
    )


@dataclass(frozen=True)
class OwnerGenerationProjection:
    stored_kwh: Decimal
    total_generated_kwh: Decimal
    exchanged_kwh_total: Decimal
    available_kwh: Decimal

    active_panel_projection: tuple[dict, ...] = ()
    current_nft_count: int | None = None

    @property
    def energy_balance_kwh(self) -> Decimal:
        """Signed residual; only its positive part is exchangeable."""
        return self.total_generated_kwh - self.exchanged_kwh_total


_TEMPORAL_SETTLEMENT_CTES = (
    '\nowner_scope AS (\n    SELECT global_id,total_generated_kwh,excha'
    "nged_kwh_total,\n           COALESCE(meta->>'temporal_energy_enabl"
    "ed','false')='true' AS temporal_enabled\n    FROM efhc_core.users "
    'WHERE global_id=ANY(CAST(:global_ids AS bigint[]))\n), '
    'panel_scope AS (\n    SELECT p.*,u.temporal_enabled,\n           '
    "COALESCE(p.meta->>'protectively_voided','false')='true' AS "
    'voided,\n           CAST(:as_of AS timestamptz) AS as_of,\n       '
    "    COALESCE((p.meta->'temporal_energy_anchor'->>'at')::timestampt"
    'z,\n                    p.last_generated_at) AS anchor_at,\n      '
    "     COALESCE((p.meta->'temporal_energy_anchor'->>'kwh')::numeric,"
    '\n                    p.generated_kwh) AS anchor_kwh\n    FROM '
    'efhc_core.panels p JOIN owner_scope u USING(global_id)\n), '
    'checked_panels AS (\n    SELECT p.*,\n           CASE\n           '
    '    WHEN voided OR (NOT is_active AND NOT is_archived)\n          '
    '         THEN generated_kwh=0\n               WHEN activated_at '
    'IS NULL OR expires_at IS NULL\n                    OR '
    'last_generated_at IS NULL OR anchor_at IS NULL THEN false\n       '
    '        WHEN expires_at<=activated_at OR anchor_at<activated_at\n '
    '                   OR anchor_at>last_generated_at OR '
    'last_generated_at>expires_at\n                    OR '
    'last_generated_at>as_of OR anchor_kwh<0\n                    OR '
    'anchor_kwh>generated_kwh\n                    OR '
    'trunc(anchor_kwh,8)<>anchor_kwh THEN false\n               WHEN '
    'NOT is_active AND is_archived\n                    AND '
    'archived_at<expires_at THEN false\n               WHEN NOT '
    'temporal_enabled AND NOT is_active\n                    AND '
    'last_generated_at<expires_at THEN false\n               ELSE '
    'true\n           END AS baseline_valid\n    FROM panel_scope p\n'
    '), panel_totals AS (\n    SELECT global_id,sum(generated_kwh) AS '
    'stored_panel_kwh,\n           bool_and(baseline_valid) AS valid\n '
    '   FROM checked_panels GROUP BY global_id\n), projection_input AS '
    '(\n    SELECT id,global_id,activated_at,anchor_at AS '
    'baseline_at,anchor_kwh AS baseline_kwh,\n           generated_kwh '
    'AS stored_kwh, last_generated_at,\n           '
    'LEAST(as_of,expires_at) AS end_at\n    FROM checked_panels\n    '
    'WHERE baseline_valid AND NOT voided AND (is_active OR '
    'is_archived)\n      AND (is_active OR anchor_at<expires_at)\n)\n'
)

_OWNER_READ_PROJECTION_CTES = _PROJECTION_CTES.replace(
    "projection_durations AS (",
    "projection_durations AS MATERIALIZED (",
    1,
)

_OWNER_PROJECTION_SQL = text(
    '\n'
    'WITH '
    f"""{_TEMPORAL_SETTLEMENT_CTES}"""
    ', '
    f"""{_OWNER_READ_PROJECTION_CTES}"""
    ', projected_tail AS (\n'
    '    SELECT global_id,sum(kwh-stored_kwh) AS additional_kwh,\n'
    '           bool_and(kwh>=stored_kwh AND vip_us>=0 AND '
    'vip_us<=elapsed_us\n'
    '                    AND remainder>=0 AND remainder<1000000) AS '
    'valid\n'
    '    FROM projection_result GROUP BY global_id\n'
    ')\n'
    'SELECT u.global_id,u.total_generated_kwh,u.exchanged_kwh_total,\n'
    '       COALESCE(t.additional_kwh,0) AS additional_kwh,\n'
    '       COALESCE(p.valid,true) AND COALESCE(t.valid,true)\n'
    '         AND u.total_generated_kwh=COALESCE(p.stored_panel_kwh,0)'
    '\n'
    '         AND u.exchanged_kwh_total>=0 AND '
    'u.total_generated_kwh>=0 AS valid\n'
    'FROM owner_scope u\n'
    'LEFT JOIN panel_totals p USING(global_id)\n'
    'LEFT JOIN projected_tail t USING(global_id)\n'
    'ORDER BY u.global_id\n'
)


# Snapshot-only extension: reuse the same qualified projection rows.
_OWNER_SNAPSHOT_SQL = text(
    str(_OWNER_PROJECTION_SQL).replace(
        "AS valid\nFROM owner_scope u",
        (
            'AS valid,\n       COALESCE((SELECT '
            "jsonb_agg(jsonb_build_object(\n           'panel_id', "
            "r.id::text,\n           'generated_kwh', "
            "trunc(r.kwh,8)::text,\n           'remainder', "
            "r.remainder::integer,\n           'expires_at_us', "
            'trunc(extract(epoch FROM p.expires_at)*1000000)::text\n   '
            '    ) ORDER BY p.activated_at,r.id)\n       FROM '
            'projection_result r JOIN checked_panels p USING(id)\n     '
            '  WHERE r.global_id=u.global_id AND p.is_active AND '
            "p.expires_at>p.as_of\n       ), '[]'::jsonb) AS "
            'active_panel_projection,\n       CASE WHEN CAST(:as_of AS '
            'timestamptz)<(SELECT at FROM capacity_cutover)\n          '
            '  THEN NULL ELSE (SELECT count(DISTINCT n.nft_address)\n  '
            '                         FROM efhc_core.wallet_bindings '
            'w\n                           JOIN '
            'efhc_core.vip_nft_owners n\n                             '
            'ON n.wallet_address=w.wallet_address\n                    '
            '       WHERE w.global_id=u.global_id AND w.is_active AND '
            'w.proof_verified\n                             AND '
            "n.source='snapshot' AND n.superseded_at IS NULL)\n       "
            'END AS current_nft_count\nFROM owner_scope u'
        ),
    )
)


async def project_owner_generation(
    db: AsyncSession,
    *,
    global_ids: list[int],
    as_of: datetime,
    include_active_panels: bool = False,
) -> dict[int, OwnerGenerationProjection]:
    (
        'One read-only batch of candidate lifetime totals from '
        'existing checkpoints.\n\n    This is a prospective shadow '
        'read, not authorization to change a legacy\n    checkpoint or '
        'spend funds. Caller must qualify historical cutover and\n    '
        'late evidence before making it authoritative. A missing or '
        'inconsistent\n    operational baseline fails closed rather '
        'than inventing energy.\n    '
    )
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("aware generation boundary required")
    ids = sorted(set(int(gid) for gid in global_ids))
    if not ids:
        return {}
    if len(ids) > 1000 or any(gid <= 0 for gid in ids):
        raise ValueError("invalid generation owner batch")
    result = await db.execute(
        _OWNER_SNAPSHOT_SQL
        if include_active_panels
        else _OWNER_PROJECTION_SQL,
        {
            "global_ids": ids,
            "as_of": as_of,
            **_rate_params(),
        },
    )
    projections: dict[int, OwnerGenerationProjection] = {}
    for row in result:
        gid, stored, exchanged, additional, valid = row[:5]
        if not valid or additional < 0:
            raise ValueError(
                f"unqualified generation baseline for owner {gid}"
            )
        total = Decimal(stored) + Decimal(additional)
        projections[int(gid)] = OwnerGenerationProjection(
            Decimal(stored),
            total,
            Decimal(exchanged),
            max(Decimal("0"), total - Decimal(exchanged)),
            tuple(row[5]) if include_active_panels else (),
            int(row[6])
            if include_active_panels and row[6] is not None
            else None,
        )
    if set(projections) != set(ids):
        raise ValueError("unknown generation owner")
    return projections


@dataclass(frozen=True)
class ObservedOwnerGeneration:
    (
        "Qualified lifetime amount at this database statement's "
        'observed time.'
    )

    global_id: int
    as_of: datetime
    total_generated_kwh: Decimal | None


# Use the same qualified owner D8 projection in the same statement
# snapshot.
# There is no caller-supplied historical timestamp and no interval
# inference.
_OWNER_OBSERVATION_SQL = text(
    str(_OWNER_PROJECTION_SQL)
    .replace(
        "CAST(:as_of AS timestamptz) AS as_of",
        "statement_timestamp() AS as_of",
        1,
    )
    .replace(
        "AS valid\nFROM owner_scope u",
        (
            'AND u.temporal_enabled AS valid, statement_timestamp() AS '
            'observed_at, u.total_generated_kwh + '
            'COALESCE(t.additional_kwh,0) AS observed_total\nFROM '
            'owner_scope u'
        ),
        1,
    )
)


async def observe_current_owner_generation(
    db: AsyncSession,
    *,
    global_ids: list[int],
) -> dict[int, ObservedOwnerGeneration]:
    (
        'Observe lifetime totals once, returning invalid owners as '
        'unavailable.\n\n    This is an exact D8 observation of the '
        'current qualified snapshot, not\n    a claim about historical '
        'generation or future finality of VIP evidence.\n    '
    )
    ids = sorted(set(int(gid) for gid in global_ids))
    if not ids:
        return {}
    if len(ids) > 1000 or any(gid <= 0 for gid in ids):
        raise ValueError("invalid generation owner batch")
    result = await db.execute(
        _OWNER_OBSERVATION_SQL,
        {
            "global_ids": ids,
            **_rate_params(),
        },
    )
    observations: dict[int, ObservedOwnerGeneration] = {}
    owner_set = set(ids)
    for (
        gid,
        _,
        _,
        additional,
        valid,
        observed_at,
        observed_total,
    ) in result:
        owner = int(gid)
        if owner not in owner_set or owner in observations:
            raise ValueError("invalid current generation owner result")
        total = None
        if valid and additional >= 0:
            candidate = Decimal(observed_total)
            if candidate.is_finite() and candidate >= 0:
                _, denominator = candidate.as_integer_ratio()
                if 100_000_000 % denominator == 0:
                    total = candidate
        observations[owner] = ObservedOwnerGeneration(
            owner, observed_at, total
        )
    return observations


@dataclass(frozen=True)
class ReportingBoundaryEvidence:
    (
        'Exact existing D8 projection at 13:00, with reproducible '
        'prefix evidence.'
    )

    global_id: int
    boundary: datetime
    total_generated_kwh: Decimal
    boundary_proof: str
    previous_prefix_proof: str
    new_panel_protection: bool


# Reporting-only proof. No new generation formula: use the existing
# qualified
# projection with the exact historical boundary. A late settlement can
# make
# that projection unavailable; do not override its baseline validity
# checks.
# A normalized prefix of panel lifecycle/immutable anchors and clipped
# VIP
# evidence detects corrections to a previously recorded cumulative
# boundary.
# Ordinary archive transitions preserve (active OR archived). Protective
# deactivation/reactivation records are retained in protective_events.
_REPORT_BOUNDARY_SQL = text(
    str(_OWNER_PROJECTION_SQL)
    .replace(
        """
SELECT u.global_id,u.total_generated_kwh,u.exchanged_kwh_total,""",
        (
            ', report_boundaries(boundary) AS (\n    VALUES '
            '(CAST(:report_start AS timestamptz)), (CAST(:as_of AS '
            'timestamptz))\n), panel_prefixes AS (\n    SELECT '
            'p.global_id,b.boundary,\n           '
            'jsonb_agg(jsonb_build_array(\n               '
            'p.id,p.created_at,p.activated_at,p.expires_at,\n          '
            '     p.anchor_at,p.anchor_kwh,p.voided,\n               '
            '(p.is_active OR p.is_archived),\n               '
            "COALESCE(p.meta->'protective_events','[]'::jsonb)\n       "
            '    ) ORDER BY p.id) AS evidence\n    FROM panel_scope p '
            'CROSS JOIN report_boundaries b\n    WHERE '
            'p.created_at<b.boundary\n    GROUP BY '
            'p.global_id,b.boundary\n), vip_prefixes AS (\n    SELECT '
            'v.global_id,b.boundary,\n           jsonb_agg(CASE WHEN '
            'b.boundary>(SELECT at FROM capacity_cutover)\n            '
            '          AND v.vip_from>=(SELECT at FROM '
            'capacity_cutover)\n                THEN '
            'jsonb_build_array(v.vip_from,LEAST(v.vip_until,b.boundary)'
            ',\n                                       '
            'v.prefix_us,v.nft_count)\n                ELSE '
            'jsonb_build_array(v.vip_from,LEAST(v.vip_until,b.boundary)'
            ',\n                                       v.prefix_us)\n  '
            '              END ORDER BY v.vip_from) AS evidence\n    '
            'FROM efhc_core.vip_periods v JOIN owner_scope u '
            'USING(global_id)\n    CROSS JOIN report_boundaries b\n    '
            'WHERE v.vip_from<b.boundary\n    GROUP BY '
            'v.global_id,b.boundary\n), report_proofs AS (\n    SELECT '
            'u.global_id,b.boundary,\n           '
            'encode(sha256(convert_to(jsonb_build_array(\n             '
            "  'efhc-daily-prefix-proof',\n               "
            'CAST(:base_units AS text),CAST(:vip_units AS text),\n     '
            '          u.temporal_enabled,\n               '
            "COALESCE(p.evidence,'[]'::jsonb),COALESCE(v.evidence,'[]':"
            ":jsonb)\n           )::text,'UTF8')),'hex') AS proof\n    "
            'FROM owner_scope u CROSS JOIN report_boundaries b\n    '
            'LEFT JOIN panel_prefixes p USING(global_id,boundary)\n    '
            'LEFT JOIN vip_prefixes v USING(global_id,boundary)\n), '
            'new_panel_protection AS (\n    SELECT '
            'global_id,bool_or(voided OR\n        '
            "COALESCE(meta->'protective_events','[]'::jsonb)<>'[]'::jso"
            'nb) AS changed\n    FROM panel_scope\n    WHERE '
            'created_at>=CAST(:report_start AS timestamptz)\n    GROUP '
            'BY global_id\n)\nSELECT u.global_id,u.total_generated_kwh,'
            'u.exchanged_kwh_total,'
        ),
        1,
    )
    .replace(
        "AS valid\nFROM owner_scope u",
        (
            'AND u.temporal_enabled AS valid,\n       '
            'u.total_generated_kwh + COALESCE(t.additional_kwh,0) AS '
            'boundary_total,\n       (SELECT proof FROM report_proofs '
            'p WHERE p.global_id=u.global_id\n           AND '
            'p.boundary=CAST(:as_of AS timestamptz)) AS '
            'boundary_proof,\n       (SELECT proof FROM report_proofs '
            'p WHERE p.global_id=u.global_id\n           AND '
            'p.boundary=CAST(:report_start AS timestamptz)) AS '
            'previous_prefix_proof,\n       COALESCE((SELECT n.changed '
            'FROM new_panel_protection n\n                 WHERE '
            'n.global_id=u.global_id),false) AS new_panel_protection\n'
            'FROM owner_scope u'
        ),
        1,
    )
)


async def read_reporting_boundary_evidence(
    db: AsyncSession,
    *,
    global_ids: list[int],
    period_start: datetime,
    period_end: datetime,
) -> dict[int, ReportingBoundaryEvidence]:
    (
        'One bounded read; unavailable owners omitted, without guessed '
        'history.'
    )
    from datetime import UTC, time, timedelta

    ids = sorted(set(global_ids))
    if not ids:
        return {}
    if len(ids) > 1000 or any(
        type(gid) is not int or gid <= 0 for gid in ids
    ):
        raise ValueError("invalid reporting owner batch")
    if (
        period_start.utcoffset() is None
        or period_end.utcoffset() is None
    ):
        raise ValueError("aware reporting boundary required")
    start, end = (
        period_start.astimezone(UTC),
        period_end.astimezone(UTC),
    )
    if start.time() != time(13) or end - start != timedelta(days=1):
        raise ValueError("exact 13:00 UTC reporting interval required")
    rows = await db.execute(
        _REPORT_BOUNDARY_SQL,
        {
            "global_ids": ids,
            "as_of": end,
            "report_start": start,
            **_rate_params(),
        },
    )
    evidence: dict[int, ReportingBoundaryEvidence] = {}
    owners = set(ids)
    for (
        gid,
        _,
        _,
        additional,
        valid,
        total,
        proof,
        previous,
        protected,
    ) in rows:
        owner = int(gid)
        if owner not in owners or owner in evidence:
            raise ValueError("unexpected reporting boundary result")
        if not valid or additional < 0:
            continue
        value = Decimal(total)
        if (
            not value.is_finite()
            or value < 0
            or 100_000_000 % value.as_integer_ratio()[1]
        ):
            continue
        if not isinstance(proof, str) or not isinstance(previous, str):
            continue
        if len(proof) != 64 or len(previous) != 64:
            continue
        evidence[owner] = ReportingBoundaryEvidence(
            owner,
            end,
            value,
            proof,
            previous,
            bool(protected),
        )
    return evidence


@dataclass(frozen=True)
class ReportingIntervalEvidence:
    (
        'Exact read-only interval from independently qualified panel '
        'endpoints.'
    )

    global_id: int
    period_start: datetime
    period_end: datetime
    generated_kwh: Decimal
    proof: str


# Use the existing current owner/checkpoint guards, but project
# historical
# endpoints from immutable anchors independently of a previous report.
# Ordinary archival preserves generation; protected mutations are not
# treated as ordinary generation when their history cannot be qualified.
_REPORT_INTERVAL_OWNER_CTES = _TEMPORAL_SETTLEMENT_CTES.split(
    ", projection_input AS (",
    1,
)[0].replace(
    "CAST(:as_of AS timestamptz) AS as_of",
    "statement_timestamp() AS as_of",
    1,
)

_REPORT_INTERVAL_SQL = text(
    '\n'
    'WITH '
    f"""{_REPORT_INTERVAL_OWNER_CTES}"""
    ',\n'
    'interval_panels AS (\n'
    '    SELECT p.*,\n'
    '           LEAST(p.expires_at,GREATEST(CAST(:report_start AS '
    'timestamptz),\n'
    '                                      p.activated_at)) AS '
    'start_at,\n'
    '           LEAST(p.expires_at,CAST(:report_end AS timestamptz)) '
    'AS end_at,\n'
    '           (p.baseline_valid AND NOT p.voided AND (p.is_active OR '
    'p.is_archived)\n'
    "            AND COALESCE(p.meta->'protective_events','[]'::jsonb)="
    "'[]'::jsonb\n"
    '            AND p.created_at<=p.activated_at\n'
    '            AND p.anchor_at<=GREATEST(CAST(:report_start AS '
    'timestamptz),p.activated_at)\n'
    '            AND (p.activated_at<CAST(:report_start AS '
    'timestamptz) OR\n'
    '                 (p.anchor_at=p.activated_at AND '
    'p.anchor_kwh=0))) AS qualified\n'
    '    FROM checked_panels p\n'
    '    WHERE p.created_at<CAST(:report_end AS timestamptz)\n'
    '      AND p.activated_at<CAST(:report_end AS timestamptz)\n'
    '      AND p.expires_at>CAST(:report_start AS timestamptz)\n'
    '), projection_input AS (\n'
    '    SELECT p.id,p.global_id,p.activated_at,p.anchor_at AS '
    'baseline_at,p.anchor_kwh AS baseline_kwh,\n'
    "           CASE WHEN z.kind='start' THEN p.start_at ELSE p.end_at "
    'END AS end_at,\n'
    '           z.kind\n'
    "    FROM interval_panels p CROSS JOIN (VALUES ('start'),('end')) "
    'z(kind)\n'
    '    WHERE p.qualified\n'
    '), '
    f"""{_PROJECTION_CTES}"""
    ', deltas AS (\n'
    '    SELECT global_id,id,\n'
    "           SUM(CASE WHEN kind='end' THEN kwh ELSE -kwh END) AS "
    'delta,\n'
    '           COUNT(*)=2 AND bool_and(vip_us>=0 AND '
    'vip_us<=elapsed_us\n'
    '                          AND remainder>=0 AND remainder<1000000) '
    'AS valid,\n'
    '           jsonb_agg(jsonb_build_array(kind,baseline_at,baseline_k'
    'wh,end_at,\n'
    '                                       vip_us,remainder,kwh) '
    'ORDER BY kind) AS endpoints\n'
    '    FROM projection_result GROUP BY global_id,id\n'
    '), interval_totals AS (\n'
    '    SELECT p.global_id,\n'
    '           SUM(d.delta) AS generated_kwh,\n'
    '           bool_and(COALESCE(p.qualified AND d.valid AND '
    'd.delta>=0,false)) AS valid,\n'
    '           jsonb_agg(jsonb_build_array(p.id,p.created_at,p.activat'
    'ed_at,p.expires_at,\n'
    '                                       d.endpoints) ORDER BY '
    'p.id) AS evidence\n'
    '    FROM interval_panels p LEFT JOIN deltas d '
    'USING(global_id,id)\n'
    '    GROUP BY p.global_id\n'
    ')\n'
    'SELECT u.global_id,COALESCE(t.generated_kwh,0),\n'
    '       u.temporal_enabled AND COALESCE(p.valid,true) AND '
    'COALESCE(t.valid,true)\n'
    '         AND u.total_generated_kwh=COALESCE(p.stored_panel_kwh,0)'
    '\n'
    '         AND u.exchanged_kwh_total>=0 AND '
    'u.total_generated_kwh>=0\n'
    '         AND EXISTS (SELECT 1 FROM efhc_core.users a\n'
    '                     WHERE a.global_id=u.global_id AND '
    'a.created_at<CAST(:report_end AS timestamptz))\n'
    '         AND CAST(:report_end AS '
    'timestamptz)<=statement_timestamp() AS valid,\n'
    '       encode(sha256(convert_to(jsonb_build_array(\n'
    "           'efhc-daily-direct-interval-proof',u.global_id,\n"
    '           CAST(:report_start AS timestamptz),CAST(:report_end AS '
    'timestamptz),\n'
    '           CAST(:base_units AS text),CAST(:vip_units AS text),\n'
    "           COALESCE(t.evidence,'[]'::jsonb)\n"
    "       )::text,'UTF8')),'hex') AS proof\n"
    'FROM owner_scope u LEFT JOIN panel_totals p USING(global_id)\n'
    'LEFT JOIN interval_totals t USING(global_id)\n'
    'ORDER BY u.global_id\n'
)


async def read_reporting_interval_evidence(
    db: AsyncSession,
    *,
    global_ids: list[int],
    period_start: datetime,
    period_end: datetime,
) -> dict[int, ReportingIntervalEvidence]:
    (
        'One bounded historical read; absent proof is not zero '
        'generation.'
    )
    from datetime import UTC, time, timedelta

    ids = sorted(set(global_ids))
    if not ids:
        return {}
    if len(ids) > 1000 or any(
        type(gid) is not int or gid <= 0 for gid in ids
    ):
        raise ValueError("invalid reporting owner batch")
    if (
        period_start.utcoffset() is None
        or period_end.utcoffset() is None
    ):
        raise ValueError("aware reporting boundary required")
    start, end = (
        period_start.astimezone(UTC),
        period_end.astimezone(UTC),
    )
    if start.time() != time(13) or end - start != timedelta(days=1):
        raise ValueError("exact 13:00 UTC reporting interval required")
    rows = await db.execute(
        _REPORT_INTERVAL_SQL,
        {
            "global_ids": ids,
            "report_start": start,
            "report_end": end,
            **_rate_params(),
        },
    )
    evidence: dict[int, ReportingIntervalEvidence] = {}
    owners = set(ids)
    for gid, amount, valid, proof in rows:
        owner = int(gid)
        if owner not in owners or owner in evidence:
            raise ValueError("unexpected reporting interval result")
        if not valid:
            continue
        value = Decimal(amount)
        if (
            not value.is_finite()
            or value < 0
            or 100_000_000 % value.as_integer_ratio()[1]
        ):
            continue
        if not isinstance(proof, str) or len(proof) != 64:
            continue
        evidence[owner] = ReportingIntervalEvidence(
            owner, start, end, value, proof
        )
    return evidence


# Immutable per-panel anchor is stored in existing JSONB only after a
# protected owner cutover. Later settlements do not move this anchor;
# late proven VIP and fractional D8 tails are therefore never discarded.
_SETTLE_OWNER_SQL = text(
    '\n'
    'WITH '
    f"""{_TEMPORAL_SETTLEMENT_CTES}"""
    ', '
    f"""{_PROJECTION_CTES}"""
    ', totals AS (\n'
    '    SELECT global_id,sum(kwh-stored_kwh) AS delta,\n'
    '           bool_and(kwh>=stored_kwh AND vip_us>=0 AND '
    'vip_us<=elapsed_us\n'
    '                    AND remainder>=0 AND remainder<1000000) AS '
    'valid\n'
    '    FROM projection_result GROUP BY global_id\n'
    '), eligibility AS (\n'
    '    SELECT u.global_id,COALESCE(t.delta,0) AS delta,\n'
    '           u.temporal_enabled AND COALESCE(p.valid,true) AND '
    'COALESCE(t.valid,true)\n'
    '            AND u.total_generated_kwh=COALESCE(p.stored_panel_kwh,'
    '0)\n'
    '            AND u.exchanged_kwh_total>=0 AND '
    'u.total_generated_kwh>=0 AS valid\n'
    '    FROM owner_scope u LEFT JOIN panel_totals p USING(global_id)\n'
    '    LEFT JOIN totals t USING(global_id)\n'
    '), panel_write AS (\n'
    '    UPDATE efhc_core.panels p\n'
    '       SET generated_kwh=r.kwh,last_generated_at=r.end_at,\n'
    "           meta=COALESCE(p.meta,'{}'::jsonb) ||\n"
    "                jsonb_build_object('temporal_energy_anchor',\n"
    "                    jsonb_build_object('at',r.baseline_at,'kwh',r."
    'baseline_kwh))\n'
    '      FROM projection_result r JOIN eligibility e '
    'USING(global_id)\n'
    '     WHERE p.id=r.id AND e.valid\n'
    '       AND (p.generated_kwh<>r.kwh OR '
    'p.last_generated_at<>r.end_at\n'
    '            OR NOT COALESCE(p.meta ? '
    "'temporal_energy_anchor',false))\n"
    '    RETURNING p.id\n'
    '), user_write AS (\n'
    '    UPDATE efhc_core.users u\n'
    '       SET total_generated_kwh=u.total_generated_kwh+e.delta,\n'
    '           updated_at=now()\n'
    '      FROM eligibility e\n'
    '     WHERE u.global_id=e.global_id AND e.valid AND e.delta>0\n'
    '    RETURNING u.total_generated_kwh\n'
    ')\n'
    'SELECT e.valid,e.delta,\n'
    '       COALESCE((SELECT total_generated_kwh FROM '
    'user_write),u.total_generated_kwh),\n'
    '       (SELECT count(*) FROM panel_write)\n'
    'FROM eligibility e JOIN owner_scope u USING(global_id)\n'
)


async def settle_temporal_owner_nocommit(
    db: AsyncSession,
    *,
    global_id: int,
    as_of: datetime,
) -> tuple[Decimal, Decimal]:
    (
        'Persist cumulative generation only inside an owner-locked '
        'transaction.\n\n    Caller owns the transaction and must '
        'already hold the user row lock.\n    Never advance the '
        'protected anchor, and never repair invalid history.\n    A '
        'repeated boundary is idempotent; newly proven intervals after '
        'the\n    anchor can increase the cumulative amount even '
        'before the last settlement.\n    '
    )
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("aware settlement boundary required")
    result = await db.execute(
        _SETTLE_OWNER_SQL,
        {
            "global_ids": [int(global_id)],
            "as_of": as_of,
            **_rate_params(),
        },
    )
    valid, delta, total, _ = result.one()
    if not valid:
        raise ValueError("unqualified temporal settlement baseline")
    return Decimal(delta), Decimal(total)


# Mass ranking uses the same D8 expression, with a narrower intermediate
# row, a materialized duration and a single set of owners with proven
# history.
# Individual and financial queries retain their bounded indexed lookup.

# Hourly ranking evaluates every active owner at the same boundary.
# Historical stored checkpoints stay protected. Unproven VIP history
# receives BASE only in the projected tail; no financial enrollment or
# settlement is performed by ranking.
_RANK_TEMPORAL_CTES = _TEMPORAL_SETTLEMENT_CTES.replace(
    (
        'FROM efhc_core.users WHERE global_id=ANY(CAST(:global_ids AS '
        'bigint[]))'
    ),
    "FROM efhc_core.users WHERE COALESCE(is_active,true)",
).replace(
    "SELECT p.*,u.temporal_enabled,",
    (
        'SELECT p.id,p.global_id,p.is_active,p.is_archived,p.activated_'
        'at,p.expires_at,p.archived_at,p.last_generated_at,p.generated_'
        'kwh,p.meta,u.temporal_enabled,'
    ),
)
_RANK_SCORE_CTES = (
    '\n'
    f"""{_RANK_TEMPORAL_CTES}"""
    ', '
    f"""{_OWNER_READ_PROJECTION_CTES}"""
    ', projected_tail AS (\n'
    '    SELECT global_id,sum(kwh-stored_kwh) AS additional_kwh,\n'
    '           bool_and(kwh>=stored_kwh AND vip_us>=0 AND '
    'vip_us<=elapsed_us\n'
    '                    AND remainder>=0 AND remainder<1000000) AS '
    'valid\n'
    '    FROM projection_result GROUP BY global_id\n'
    '), qualified AS (\n'
    '    SELECT u.global_id,u.total_generated_kwh+COALESCE(t.additional'
    '_kwh,0) AS score,\n'
    '           COALESCE(p.valid,true) AND COALESCE(t.valid,true)\n'
    '             AND u.total_generated_kwh=COALESCE(p.stored_panel_kwh'
    ',0)\n'
    '             AND u.exchanged_kwh_total>=0 AND '
    'u.total_generated_kwh>=0 AS valid\n'
    '    FROM owner_scope u LEFT JOIN panel_totals p USING(global_id)\n'
    '    LEFT JOIN projected_tail t USING(global_id)\n'
    '), guard AS (\n'
    '    SELECT COALESCE(bool_and(valid),true) AS valid FROM '
    'qualified\n'
    '), scores AS (\n'
    '    SELECT global_id,score FROM qualified\n'
    '), ranked AS (\n'
    '    SELECT global_id,score,DENSE_RANK() OVER (ORDER BY score '
    'DESC) AS rank_position\n'
    '    FROM scores\n'
    ')\n'
)

_RANK_WRITE_SQL = text(f"""
WITH {_RANK_SCORE_CTES}, written AS (
    UPDATE efhc_core.users u SET rank_position=r.rank_position,
        rank_calculated_at=:as_of
    FROM ranked r,guard g WHERE g.valid AND u.global_id=r.global_id
      AND u.rank_position IS DISTINCT FROM r.rank_position
    RETURNING u.global_id
)
SELECT valid,(SELECT count(*) FROM written) FROM guard
""")


async def write_projected_daily_ranks(
    db: AsyncSession, *, as_of: datetime
):
    (
        'Persist only changed derived hourly ranks, not a copy of '
        'generation.'
    )
    result = await db.execute(
        _RANK_WRITE_SQL, {"as_of": as_of, **_rate_params()}
    )
    valid, changed = result.one()
    if not valid:
        raise ValueError("unqualified rank projection")
    return valid, int(changed)


_PANEL_PAGE_PROJECTION_SQL = text(f"""
WITH {_TEMPORAL_SETTLEMENT_CTES}, {_PROJECTION_CTES}
SELECT p.id,COALESCE(r.kwh,p.generated_kwh),COALESCE(r.vip_us,0),
       COALESCE(r.elapsed_us,0),p.generated_kwh,p.baseline_valid
FROM checked_panels p LEFT JOIN projection_result r USING(id)
WHERE p.id=ANY(CAST(:panel_ids AS bigint[]))
""")


async def project_panel_page(
    db: AsyncSession,
    *,
    global_id: int,
    panel_ids: list[int],
    as_of: datetime,
) -> dict[int, Decimal]:
    if not panel_ids:
        return {}
    if (
        len(panel_ids) > 100
        or as_of.tzinfo is None
        or as_of.utcoffset() is None
    ):
        raise ValueError("invalid panel page projection")
    # Read every owner's lifecycle for VIP capacity, but only project
    # this
    # requested page. Applying pagination to panel_scope would corrupt
    # rank.
    query = text(
        str(_PANEL_PAGE_PROJECTION_SQL).replace(
            (
                'WHERE baseline_valid AND NOT voided AND (is_active OR '
                'is_archived)'
            ),
            (
                'WHERE id=ANY(CAST(:panel_ids AS bigint[])) AND '
                'baseline_valid AND NOT voided AND (is_active OR '
                'is_archived)'
            ),
            1,
        )
    )
    result = await db.execute(
        query,
        {
            "global_ids": [int(global_id)],
            "panel_ids": panel_ids,
            "as_of": as_of,
            **_rate_params(),
        },
    )
    out = {}
    for pid, kwh, vip_us, elapsed_us, stored, valid in result:
        if not valid or not 0 <= vip_us <= elapsed_us or kwh < stored:
            raise ValueError("unqualified panel page generation")
        out[int(pid)] = Decimal(kwh)
    if set(out) != set(panel_ids):
        raise ValueError("unknown panel page owner or panel")
    return out


_LIVE_RANK_BASE = f"""
WITH {_RANK_SCORE_CTES}
SELECT u.global_id,u.username,u.is_vip,r.score,r.rank_position
FROM ranked r JOIN efhc_core.users u USING(global_id),guard g
WHERE g.valid
"""


async def read_projected_live_rank(
    db: AsyncSession,
    *,
    as_of: datetime,
    limit: int = 100,
    global_id: int | None = None,
):
    (
        'Read-only fallback when the scheduled daily rank has no '
        'metadata.'
    )
    if global_id is None:
        sql = text(
            _LIVE_RANK_BASE
            + " ORDER BY r.rank_position,u.global_id LIMIT :limit"
        )
        params = {"limit": int(limit)}
    else:
        sql = text(_LIVE_RANK_BASE + " AND u.global_id=:gid LIMIT 1")
        params = {"gid": int(global_id)}
    return await db.execute(
        sql, {"as_of": as_of, **_rate_params(), **params}
    )



_LIVE_RANK_SNAPSHOT_SQL = text(f"""
WITH {_RANK_SCORE_CTES}
SELECT g.valid,r.global_id,r.score,r.rank_position
FROM guard g LEFT JOIN ranked r ON g.valid
ORDER BY r.rank_position,r.global_id
""")


async def stream_live_rank_snapshot(
    db: AsyncSession, *, as_of: datetime
):
    """One qualified active-owner projection; invalid guard is explicit."""
    return await db.stream(
        _LIVE_RANK_SNAPSHOT_SQL,
        {"as_of": as_of, **_rate_params()},
        execution_options={"yield_per": 1000},
    )


async def reconcile_temporal_checkpoint_nocommit(
    db: AsyncSession,
    *,
    global_id: int,
    as_of: datetime,
) -> dict[str, str]:
    (
        'Re-evaluate settled prospective generation at each unchanged '
        'checkpoint.\n\n    Caller holds the owner row lock and the '
        'collection/binding gates.\n    Anchors are immutable; no '
        'retroactive inference before them. No EFHC\n    credit/debit, '
        'no change to exchanged total. OWNER permits a negative\n    '
        'signed energy residual; new generation naturally covers it '
        'before exchange.\n    '
    )
    query = text(
        '\n'
        'WITH '
        f"""{_TEMPORAL_SETTLEMENT_CTES}"""
        ', correction_input AS (\n'
        '    SELECT id,global_id,activated_at,anchor_at AS '
        'baseline_at,anchor_kwh AS baseline_kwh,\n'
        '           generated_kwh AS stored_kwh,last_generated_at AS '
        'end_at\n'
        '    FROM checked_panels\n'
        '    WHERE baseline_valid AND NOT voided AND (is_active OR '
        'is_archived)\n'
        '), '
        f"""{
            _PROJECTION_CTES.replace(
                "FROM projection_input p", "FROM correction_input p"
            )
        }"""
        ',\n'
        'totals AS (\n'
        '    SELECT global_id,sum(kwh-stored_kwh) AS delta,\n'
        '           bool_and(kwh>=0 AND vip_us>=0 AND '
        'vip_us<=elapsed_us\n'
        '                    AND remainder>=0 AND remainder<1000000) '
        'AS valid\n'
        '    FROM projection_result GROUP BY global_id\n'
        '), eligibility AS (\n'
        '    SELECT u.global_id,u.total_generated_kwh AS previous,\n'
        '           u.exchanged_kwh_total,COALESCE(t.delta,0) AS '
        'delta,\n'
        '           u.temporal_enabled AND COALESCE(p.valid,true)\n'
        '             AND COALESCE(t.valid,true)\n'
        '             AND u.total_generated_kwh=COALESCE(p.stored_panel'
        '_kwh,0)\n'
        '             AND u.exchanged_kwh_total>=0\n'
        '             AND u.total_generated_kwh+COALESCE(t.delta,0)>=0'
        '\n'
        '             AS valid\n'
        '    FROM owner_scope u LEFT JOIN panel_totals p '
        'USING(global_id)\n'
        '    LEFT JOIN totals t USING(global_id)\n'
        '), panel_write AS (\n'
        '    UPDATE efhc_core.panels p SET '
        'generated_kwh=r.kwh,updated_at=now()\n'
        '    FROM projection_result r JOIN eligibility e '
        'USING(global_id)\n'
        '    WHERE p.id=r.id AND e.valid AND p.generated_kwh<>r.kwh\n'
        '    RETURNING p.id\n'
        '), user_write AS (\n'
        '    UPDATE efhc_core.users u\n'
        '    SET total_generated_kwh=e.previous+e.delta,updated_at=now('
        ')\n'
        '    FROM eligibility e WHERE u.global_id=e.global_id AND '
        'e.valid AND e.delta<>0\n'
        '    RETURNING u.global_id\n'
        ')\n'
        'SELECT e.valid,e.previous,e.delta,e.exchanged_kwh_total,\n'
        '       (SELECT count(*) FROM panel_write),(SELECT count(*) '
        'FROM user_write)\n'
        'FROM eligibility e\n'
        '    '
    )
    valid, previous, delta, exchanged, panels, _ = (
        await db.execute(
            query,
            {
                "global_ids": [int(global_id)],
                "as_of": as_of,
                **_rate_params(),
            },
        )
    ).one()
    if not valid:
        raise ValueError(
            
                'late collection event requires non-monotonic '
                'financial reconciliation'
            
        )
    return {
        "previous_kwh": str(previous),
        "delta_kwh": str(delta),
        "corrected_kwh": str(previous + delta),
        "exchanged_kwh": str(exchanged),
        "panels_changed": str(panels),
    }
