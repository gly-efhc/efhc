"""Read-only, bounded Cycle 0075 daily-statistics preparation.

The approved reporting boundary is the preceding 24 hours, [13:00 UTC,
13:00 UTC). This module neither claims nor sends a report.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from hashlib import sha256

from app.crud.temporal_energy_projection import (
    ObservedOwnerGeneration,
    ReportingBoundaryEvidence,
    observe_current_owner_generation,
    project_owner_generation,
    read_reporting_interval_evidence,
)
from app.models.notification_models import UserDailyReportState
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_MAX_OWNERS = 1000
_D8_SCALE = 100_000_000


class GenerationProofStatus(StrEnum):
    # A historical owner projection rejects checkpoints later than its
    # as_of.
    # VIP evidence can correct earlier amounts and a protective
    # restoration
    # removes the void timestamp. A current cumulative value is
    # consequently
    # not evidence of the historical closing balance or period
    # generation.
    HISTORICAL_INTERVAL_UNQUALIFIED = "historical_interval_unqualified"
    CURRENT_BOUNDARY_CANDIDATE_ONLY = "current_boundary_candidate_only"
    CURRENT_BASELINE_UNAVAILABLE = "current_baseline_unavailable"


@dataclass(frozen=True)
class DailyReportMetrics:
    (
        'Six daily report metrics. None means unavailable, never '
        'numeric zero.'
    )

    global_id: int
    period_start: datetime
    period_end: datetime
    generated_period_kwh: Decimal | None
    generated_total_kwh: Decimal | None
    referrals_active: int
    referrals_inactive: int
    referrals_total: int
    referrals_new_active_period: int
    generation_proof_status: GenerationProofStatus


@dataclass(frozen=True)
class GenerationBoundaryCandidate:
    (
        'Prospective D8 cumulative read, not an authorized report '
        'checkpoint.\n\n    The caller may use it to investigate a '
        'future qualified checkpoint; do\n    not store baseline_proof '
        'or derive a period delta from this candidate.\n    '
    )

    global_id: int
    as_of: datetime
    total_generated_kwh: Decimal | None
    proof_status: GenerationProofStatus


def _owner_batch(global_ids: list[int]) -> list[int]:
    if len(global_ids) > _MAX_OWNERS:
        raise ValueError("daily statistics owner batch too large")
    if any(
        type(gid) is not int or not 1 <= gid <= 9_999_999_999
        for gid in global_ids
    ):
        raise ValueError("invalid daily statistics owner")
    return sorted(set(global_ids))


def _aware(value: datetime) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("aware daily statistics boundary required")


# Use only surviving confirmed immutable referral edges. An edge
# entering
# the network before end is active once activated_at is before end.
# max(created_at, activated_at) recognizes already-active late
# attachments
# and prevents counting activation before the network edge existed.
# The inviter index and the existing inviter/created composite bound
# reads.
# No current panel state, VIP status, or current-time account flag is
# used.
_REFERRAL_PERIOD_SQL = text("""
SELECT u.global_id,
       count(r.id) AS referrals_total,
       count(r.id) FILTER (WHERE r.activated_at < :period_end)
           AS referrals_active,
       count(r.id) FILTER (
           WHERE r.activated_at < :period_end
             AND GREATEST(r.created_at, r.activated_at) >= :period_start
       ) AS referrals_new_active_period
FROM efhc_core.users u
LEFT JOIN efhc_core.referral_links r
    ON r.inviter_global_id = u.global_id
    AND r.created_at < :period_end
WHERE u.global_id = ANY(CAST(:global_ids AS bigint[]))
  AND u.created_at < :period_end
GROUP BY u.global_id
ORDER BY u.global_id
""")


async def read_daily_report_metrics(
    db: AsyncSession,
    *,
    global_ids: list[int],
    period_start: datetime,
    period_end: datetime,
) -> dict[int, DailyReportMetrics]:
    (
        'Read confirmed referrals at the exclusive end of a supplied '
        'period.\n\n    A deleted edge cannot be reconstructed from '
        'the surviving table;\n    the result is the confirmed edge '
        'history available in this snapshot.\n    An owner absent at '
        'the boundary is omitted, not given synthetic zeros.\n    '
        'Energy remains unavailable until a justified '
        'historical/forward\n    qualification exists. Q41 requires '
        'retaining earlier verified values\n    with original '
        'provenance. Nothing is sent or persisted here.\n    '
    )
    _daily_period(period_start, period_end)
    ids = _owner_batch(global_ids)
    if not ids:
        return {}
    result = await db.execute(
        _REFERRAL_PERIOD_SQL,
        {
            "global_ids": ids,
            "period_start": period_start,
            "period_end": period_end,
        },
    )
    owner_set = set(ids)
    reports: dict[int, DailyReportMetrics] = {}
    for gid, count_total, count_active, count_new in result:
        total, active, newly_active = (
            int(count_total),
            int(count_active),
            int(count_new),
        )
        if not 0 <= newly_active <= active <= total:
            raise ValueError("invalid referral reporting counts")
        owner = int(gid)
        if owner not in owner_set or owner in reports:
            raise ValueError("invalid referral reporting owner result")
        reports[owner] = DailyReportMetrics(
            global_id=owner,
            period_start=period_start,
            period_end=period_end,
            generated_period_kwh=None,
            generated_total_kwh=None,
            referrals_active=active,
            referrals_inactive=total - active,
            referrals_total=total,
            referrals_new_active_period=newly_active,
            generation_proof_status=(
                GenerationProofStatus.HISTORICAL_INTERVAL_UNQUALIFIED
            ),
        )
    return reports


async def read_generation_boundary_candidates(
    db: AsyncSession,
    *,
    global_ids: list[int],
    as_of: datetime,
) -> dict[int, GenerationBoundaryCandidate]:
    (
        'One existing owner projection, for prospective checkpoint '
        'preparation.\n\n    The currently qualified finance '
        'projection uses immutable per-panel\n    anchors and exact D8 '
        'arithmetic. It refuses as_of earlier than stored\n    panel '
        'checkpoints. Its valid result is a candidate only: source\n   '
        ' history could later be corrected. A failed batch remains '
        'unavailable,\n    rather than producing an invented value or '
        'issuing N fallback reads.\n    '
    )
    _aware(as_of)
    ids = _owner_batch(global_ids)
    if not ids:
        return {}
    try:
        projections = await project_owner_generation(
            db,
            global_ids=ids,
            as_of=as_of,
        )
    except ValueError:
        return {
            gid: GenerationBoundaryCandidate(
                gid,
                as_of,
                None,
                GenerationProofStatus.CURRENT_BASELINE_UNAVAILABLE,
            )
            for gid in ids
        }

    candidates: dict[int, GenerationBoundaryCandidate] = {}
    for gid, projection in projections.items():
        total = projection.total_generated_kwh
        if not total.is_finite() or total < 0:
            raise ValueError("invalid D8 generation boundary candidate")
        _, denominator = total.as_integer_ratio()
        if _D8_SCALE % denominator:
            raise ValueError("invalid D8 generation boundary candidate")
        candidates[gid] = GenerationBoundaryCandidate(
            gid,
            as_of,
            total,
            GenerationProofStatus.CURRENT_BOUNDARY_CANDIDATE_ONLY,
        )
    return candidates


_TOTAL_PROOF = "owner_projection_statement_timestamp"
_PERIOD_PROOF_RE = re.compile(r"^[0-9a-f]{64}$")


def _daily_period(start: datetime, end: datetime) -> None:
    _aware(start)
    _aware(end)
    first = start.astimezone(UTC)
    last = end.astimezone(UTC)
    if last - first != timedelta(days=1) or (
        last.hour,
        last.minute,
        last.second,
        last.microsecond,
    ) != (13, 0, 0, 0):
        raise ValueError(
            "daily statistics requires 13:00 UTC boundaries"
        )


def _d8_integer(value: Decimal) -> Decimal:
    if (
        not isinstance(value, Decimal)
        or not value.is_finite()
        or value < 0
    ):
        raise ValueError("invalid daily report energy")
    numerator, denominator = value.as_integer_ratio()
    if _D8_SCALE % denominator:
        raise ValueError("daily report energy is not exact D8")
    units = numerator * (_D8_SCALE // denominator)
    if units >= 10**30:
        raise ValueError("daily report D8 storage limit exceeded")
    return Decimal(units)


def _kwh_from_d8(value: Decimal) -> Decimal:
    if (
        not isinstance(value, Decimal)
        or not value.is_finite()
        or value < 0
        or value >= 10**30
        or value != value.to_integral_value()
    ):
        raise ValueError("invalid persisted daily report D8 amount")
    # String construction keeps the full numeric precision independently
    # of
    # the Decimal context (the DB field has thirty integer digits).
    return Decimal(f"{int(value)}e-8")


class ReportFreshness(StrEnum):
    FRESH = "fresh"
    STALE = "stale"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class VerifiedPeriodGeneration:
    (
        'Only produced by a qualified interval proof, not lifetime '
        'subtraction.'
    )

    global_id: int
    source_start: datetime
    source_end: datetime
    kwh: Decimal
    proof: str

    def __post_init__(self) -> None:
        _owner_batch([self.global_id])
        _daily_period(self.source_start, self.source_end)
        _d8_integer(self.kwh)
        if _PERIOD_PROOF_RE.fullmatch(self.proof) is None:
            raise ValueError("missing qualified interval proof digest")


@dataclass(frozen=True)
class VerifiedTotalGeneration:
    (
        'An exact cumulative observation with its actual database '
        'timestamp.'
    )

    global_id: int
    as_of: datetime
    kwh: Decimal
    proof: str = _TOTAL_PROOF

    def __post_init__(self) -> None:
        _owner_batch([self.global_id])
        _aware(self.as_of)
        _d8_integer(self.kwh)
        if self.proof != _TOTAL_PROOF:
            raise ValueError("unknown lifetime generation proof")


@dataclass(frozen=True)
class VerifiedReferralGroup:
    (
        'The four referral counts are one indivisible report '
        'observation.'
    )

    global_id: int
    source_start: datetime
    source_end: datetime
    active: int
    inactive: int
    total: int
    newly_active: int

    def __post_init__(self) -> None:
        _owner_batch([self.global_id])
        _daily_period(self.source_start, self.source_end)
        values = (
            self.active,
            self.inactive,
            self.total,
            self.newly_active,
        )
        if (
            any(type(value) is not int or value < 0 for value in values)
            or self.total != self.active + self.inactive
            or self.newly_active > self.active
        ):
            raise ValueError("invalid atomic referral group")


@dataclass(frozen=True)
class VerifiedDailySources:
    (
        'Server-owned previously verified fields, not presentation '
        'defaults.'
    )

    generation_period: VerifiedPeriodGeneration | None = None
    generation_total: VerifiedTotalGeneration | None = None
    referrals: VerifiedReferralGroup | None = None


@dataclass(frozen=True)
class PreparedDailyReport:
    global_id: int
    period_start: datetime
    period_end: datetime
    sources: VerifiedDailySources
    generation_period_status: ReportFreshness
    generation_total_status: ReportFreshness
    referrals_status: ReportFreshness

    def state_values(
        self,
    ) -> dict[str, datetime | Decimal | int | str | None]:
        (
            'Values for the existing bounded report row; no write is '
            'performed.\n\n        Source timestamps do not change '
            'when a stale field is carried. An\n        unavailable '
            'field stays null and the renderer must show an em dash.\n '
            '       Claim and delivery state are intentionally not '
            'changed here.\n        '
        )
        period = self.sources.generation_period
        total = self.sources.generation_total
        refs = self.sources.referrals
        return {
            "global_id": self.global_id,
            "period_start": self.period_start,
            "period_end": self.period_end,
            "generated_period_kwh_d8": _d8_integer(period.kwh)
            if period
            else None,
            "generated_period_source_start": period.source_start
            if period
            else None,
            "generated_period_source_end": period.source_end
            if period
            else None,
            "generated_period_proof": period.proof if period else None,
            "generated_total_kwh_d8": _d8_integer(total.kwh)
            if total
            else None,
            "generated_total_as_of": total.as_of if total else None,
            "generated_total_proof": total.proof if total else None,
            "referrals_active": refs.active if refs else None,
            "referrals_inactive": refs.inactive if refs else None,
            "referrals_total": refs.total if refs else None,
            "referrals_new_active": refs.newly_active if refs else None,
            "referrals_source_start": refs.source_start
            if refs
            else None,
            "referrals_source_end": refs.source_end if refs else None,
        }


async def read_verified_interval_generation(
    db: AsyncSession,
    *,
    global_ids: list[int],
    period_start: datetime,
    period_end: datetime,
) -> dict[int, VerifiedPeriodGeneration]:
    (
        'Direct qualified historical generation, independent of a '
        'report checkpoint.'
    )
    _daily_period(period_start, period_end)
    evidence = await read_reporting_interval_evidence(
        db,
        global_ids=_owner_batch(global_ids),
        period_start=period_start,
        period_end=period_end,
    )
    return {
        gid: VerifiedPeriodGeneration(
            gid,
            item.period_start,
            item.period_end,
            item.generated_kwh,
            item.proof,
        )
        for gid, item in evidence.items()
    }


async def read_verified_current_totals(
    db: AsyncSession,
    *,
    global_ids: list[int],
) -> dict[int, VerifiedTotalGeneration]:
    (
        'Current cumulative D8 totals, observed in one database '
        'statement.\n\n    Invalid owners are omitted. A qualified '
        'later observation is labeled\n    with its actual time, never '
        'rewritten to the 13:00 reporting boundary.\n    '
    )
    ids = _owner_batch(global_ids)
    observations: dict[
        int, ObservedOwnerGeneration
    ] = await observe_current_owner_generation(db, global_ids=ids)
    return {
        gid: VerifiedTotalGeneration(
            gid, item.as_of, item.total_generated_kwh
        )
        for gid, item in observations.items()
        if item.total_generated_kwh is not None
    }


def referral_sources(
    metrics: DailyReportMetrics,
) -> VerifiedReferralGroup:
    return VerifiedReferralGroup(
        metrics.global_id,
        metrics.period_start,
        metrics.period_end,
        metrics.referrals_active,
        metrics.referrals_inactive,
        metrics.referrals_total,
        metrics.referrals_new_active_period,
    )


def prepare_daily_report(
    *,
    global_id: int,
    period_start: datetime,
    period_end: datetime,
    prepared_at: datetime,
    current: VerifiedDailySources,
    prior: VerifiedDailySources = VerifiedDailySources(),
) -> PreparedDailyReport:
    (
        'Pure Q41 merge of independently verified source groups.\n\n   '
        ' A missing observation does not suppress the report; it '
        'carries only the\n    last verified source (stale), or None '
        'if no source exists. A currently\n    observed lifetime total '
        'may use its actual timestamp beyond 13:00; it is\n    not '
        'represented as the historical total at the period boundary.\n '
        '   '
    )
    _owner_batch([global_id])
    _daily_period(period_start, period_end)
    _aware(prepared_at)
    if prepared_at < period_end:
        raise ValueError("daily report period has not ended")

    def same_owner(sources: VerifiedDailySources) -> None:
        for value in (
            sources.generation_period,
            sources.generation_total,
            sources.referrals,
        ):
            if value is not None and value.global_id != global_id:
                raise ValueError("daily report source owner mismatch")

    same_owner(current)
    same_owner(prior)
    for item in (current.generation_period, current.referrals):
        if item is not None and (
            item.source_start != period_start
            or item.source_end != period_end
        ):
            raise ValueError(
                "current daily report source period mismatch"
            )
    for item in (prior.generation_period, prior.referrals):
        if item is not None and item.source_end > period_end:
            raise ValueError("future daily report source")
    for total in (current.generation_total, prior.generation_total):
        if total is not None and total.as_of > prepared_at:
            raise ValueError("future generation observation")
    if (
        current.generation_total is not None
        and current.generation_total.as_of < period_end
    ):
        raise ValueError(
            "current generation observation precedes period end"
        )

    period = current.generation_period or prior.generation_period
    refs = current.referrals or prior.referrals
    # Prefer the newest verified cumulative observation, independently
    # of
    # whether it arrived through this preparation or the previous row.
    totals = [
        item
        for item in (current.generation_total, prior.generation_total)
        if item is not None
    ]
    total = max(totals, key=lambda item: item.as_of) if totals else None

    def freshness(value: object, fresh: bool) -> ReportFreshness:
        if value is None:
            return ReportFreshness.UNAVAILABLE
        return ReportFreshness.FRESH if fresh else ReportFreshness.STALE

    return PreparedDailyReport(
        global_id,
        period_start,
        period_end,
        VerifiedDailySources(period, total, refs),
        freshness(
            period,
            period is not None and period.source_end == period_end,
        ),
        freshness(
            total, total is not None and total.as_of >= period_end
        ),
        freshness(
            refs, refs is not None and refs.source_end == period_end
        ),
    )


def read_prior_verified_sources(
    state: UserDailyReportState,
) -> VerifiedDailySources:
    (
        'Restore only fully proven server-side groups from the bounded '
        'row.\n\n    No older value without source provenance can be '
        'promoted to verified.\n    '
    )
    gid = state.global_id
    period = None
    if (
        state.generated_period_kwh_d8 is not None
        and state.generated_period_source_start is not None
        and state.generated_period_source_end is not None
        and state.generated_period_proof is not None
    ):
        try:
            period = VerifiedPeriodGeneration(
                gid,
                state.generated_period_source_start,
                state.generated_period_source_end,
                _kwh_from_d8(state.generated_period_kwh_d8),
                state.generated_period_proof,
            )
        except ValueError:
            period = None
    total = None
    if (
        state.generated_total_kwh_d8 is not None
        and state.generated_total_as_of is not None
        and state.generated_total_proof is not None
    ):
        try:
            total = VerifiedTotalGeneration(
                gid,
                state.generated_total_as_of,
                _kwh_from_d8(state.generated_total_kwh_d8),
                state.generated_total_proof,
            )
        except ValueError:
            total = None
    refs = None
    if (
        state.referrals_source_start is not None
        and state.referrals_source_end is not None
        and state.referrals_active is not None
        and state.referrals_inactive is not None
        and state.referrals_total is not None
        and state.referrals_new_active is not None
    ):
        try:
            refs = VerifiedReferralGroup(
                gid,
                state.referrals_source_start,
                state.referrals_source_end,
                state.referrals_active,
                state.referrals_inactive,
                state.referrals_total,
                state.referrals_new_active,
            )
        except ValueError:
            refs = None
    return VerifiedDailySources(period, total, refs)


@dataclass(frozen=True)
class ForwardBoundaryResult:
    generation_period: VerifiedPeriodGeneration | None
    baseline_at: datetime
    baseline_total_kwh_d8: Decimal
    baseline_proof: str


def qualify_forward_boundary(
    state: UserDailyReportState | None,
    *,
    evidence: ReportingBoundaryEvidence,
    global_id: int,
    period_start: datetime,
    period_end: datetime,
) -> ForwardBoundaryResult:
    (
        'Capture a verified end boundary; only subtract an unchanged '
        'prior proof.\n\n    This never subtracts two unrelated '
        'cumulative observations. Both exact\n    13:00 totals use the '
        'existing financial projection. Reconstructing the\n    '
        'previous prefix must reproduce its stored proof, including '
        'protected\n    panel lifecycle, immutable anchors, rate and '
        'VIP evidence. A protected\n    operation on a newly created '
        'panel also makes its interval ambiguous.\n    '
    )
    _daily_period(period_start, period_end)
    if (
        evidence.global_id != global_id
        or evidence.boundary != period_end
    ):
        raise ValueError(
            "reporting boundary owner or interval mismatch"
        )
    if not _PERIOD_PROOF_RE.fullmatch(evidence.boundary_proof):
        raise ValueError("invalid current reporting boundary proof")
    if not _PERIOD_PROOF_RE.fullmatch(evidence.previous_prefix_proof):
        raise ValueError("invalid prior reporting prefix")
    end_d8 = _d8_integer(evidence.total_generated_kwh)
    period = None
    if (
        state is not None
        and state.global_id == global_id
        and state.baseline_at == period_start
        and state.baseline_total_kwh_d8 is not None
        and state.baseline_proof == evidence.previous_prefix_proof
        and not evidence.new_panel_protection
    ):
        # The storage field is an exact integer in NUMERIC(30,0), not
        # kWh.
        prior = state.baseline_total_kwh_d8
        _kwh_from_d8(
            prior
        )  # Validate the persisted source before using it.
        if end_d8 >= prior:
            delta = Decimal(int(end_d8) - int(prior))
            proof = sha256(
                "|".join(
                    (
                        "efhc-daily-interval-proof",
                        str(global_id),
                        period_start.isoformat(),
                        period_end.isoformat(),
                        str(int(prior)),
                        str(int(end_d8)),
                        evidence.previous_prefix_proof,
                        evidence.boundary_proof,
                    )
                ).encode("utf-8")
            ).hexdigest()
            period = VerifiedPeriodGeneration(
                global_id,
                period_start,
                period_end,
                _kwh_from_d8(delta),
                proof,
            )
    return ForwardBoundaryResult(
        period, period_end, end_d8, evidence.boundary_proof
    )
