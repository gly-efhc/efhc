"""Scoped qualification of the new reporting source in native isolated CI."""
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import json

import pytest
from sqlalchemy import text

from app.core.system_locks import get_rate_base_d8
from app.crud.daily_reporting_projection import qualify_forward_boundary
from app.crud.temporal_energy_projection import read_reporting_boundary_evidence
from app.models.notification_models import UserDailyReportState


@pytest.mark.asyncio
async def test_daily_report_only_subtracts_confirmed_unchanged_prefix(db_session):
    start = datetime(2026, 12, 20, 13, tzinfo=UTC)
    end = start + timedelta(days=1)
    activation = start - timedelta(hours=1)
    gid = int((await db_session.execute(text(
        "INSERT INTO efhc_core.users (meta,created_at) "
        "VALUES (CAST(:meta AS jsonb),:created) RETURNING global_id"
    ), {"meta": json.dumps({"temporal_energy_enabled": True}), "created": activation})).scalar_one())
    meta = {"temporal_energy_anchor": {"at": activation.isoformat(), "kwh": "0.00000000"}}
    panel = int((await db_session.execute(text(
        "INSERT INTO efhc_core.panels "
        "(global_id,public_id,created_at,activated_at,expires_at,last_generated_at,meta) "
        "VALUES (:gid,'PNL-98765432',:activated,:activated,:expires,:activated,CAST(:meta AS jsonb)) "
        "RETURNING id"
    ), {
        "gid": gid, "activated": activation, "expires": activation + timedelta(days=180),
        "meta": json.dumps(meta),
    })).scalar_one())
    first = (await read_reporting_boundary_evidence(
        db_session, global_ids=[gid], period_start=start-timedelta(days=1), period_end=start,
    ))[gid]
    baseline = qualify_forward_boundary(
        None, evidence=first, global_id=gid,
        period_start=start-timedelta(days=1), period_end=start,
    )
    assert baseline.generation_period is None
    state = UserDailyReportState(
        global_id=gid, baseline_at=baseline.baseline_at,
        baseline_total_kwh_d8=baseline.baseline_total_kwh_d8,
        baseline_proof=baseline.baseline_proof,
    )
    closing = (await read_reporting_boundary_evidence(
        db_session, global_ids=[gid], period_start=start, period_end=end,
    ))[gid]
    qualified = qualify_forward_boundary(
        state, evidence=closing, global_id=gid, period_start=start, period_end=end,
    )
    assert qualified.generation_period is not None
    assert qualified.generation_period.kwh == Decimal(get_rate_base_d8()) * 86400
    # A change in the pre-existing panel's protective evidence must not be
    # misreported as ordinary interval generation (never real user data).
    meta["protective_events"] = [{"op": "fixture_only", "at": end.isoformat()}]
    await db_session.execute(text(
        "UPDATE efhc_core.panels SET meta=CAST(:meta AS jsonb) WHERE id=:panel"
    ), {"meta": json.dumps(meta), "panel": panel})
    changed = (await read_reporting_boundary_evidence(
        db_session, global_ids=[gid], period_start=start, period_end=end,
    ))[gid]
    assert qualify_forward_boundary(
        state, evidence=changed, global_id=gid, period_start=start, period_end=end,
    ).generation_period is None


@pytest.mark.asyncio
async def test_daily_report_direct_interval_without_previous_report(db_session):
    """A later settlement and a mid-period activation need no prior summary."""
    from app.crud.daily_reporting_projection import read_verified_interval_generation

    now = (await db_session.execute(text("SELECT statement_timestamp()"))).scalar_one()
    end = now.astimezone(UTC).replace(hour=13, minute=0, second=0, microsecond=0) - timedelta(days=1)
    start = end - timedelta(days=1)
    activation = start - timedelta(hours=1)
    second_activation = start + timedelta(hours=12)
    checkpoint = end + timedelta(hours=1)
    rate = Decimal(get_rate_base_d8())
    first_stored = rate * Decimal(26 * 3600)
    gid = int((await db_session.execute(text(
        "INSERT INTO efhc_core.users (meta,created_at,total_generated_kwh) "
        "VALUES (CAST(:meta AS jsonb),:created,:total) RETURNING global_id"
    ), {
        "meta": json.dumps({"temporal_energy_enabled": True}),
        "created": activation, "total": first_stored,
    })).scalar_one())
    for public_id, activated, recorded, stored in (
        ("PNL-98765433", activation, checkpoint, first_stored),
        ("PNL-98765434", second_activation, second_activation, Decimal("0")),
    ):
        meta = {"temporal_energy_anchor": {"at": activated.isoformat(), "kwh": "0.00000000"}}
        await db_session.execute(text(
            "INSERT INTO efhc_core.panels "
            "(global_id,public_id,created_at,activated_at,expires_at,last_generated_at,generated_kwh,meta) "
            "VALUES (:gid,:public_id,:activated,:activated,:expires,:recorded,:stored,CAST(:meta AS jsonb))"
        ), {
            "gid": gid, "public_id": public_id, "activated": activated,
            "expires": activated + timedelta(days=180), "recorded": recorded,
            "stored": stored, "meta": json.dumps(meta),
        })
    before = (await db_session.execute(text(
        "SELECT total_generated_kwh FROM efhc_core.users WHERE global_id=:gid"
    ), {"gid": gid})).scalar_one()
    result = (await read_verified_interval_generation(
        db_session, global_ids=[gid], period_start=start, period_end=end,
    ))[gid]
    assert result.kwh == rate * Decimal(36 * 3600)
    assert result.source_start == start and result.source_end == end
    after = (await db_session.execute(text(
        "SELECT total_generated_kwh FROM efhc_core.users WHERE global_id=:gid"
    ), {"gid": gid})).scalar_one()
    assert before == after == first_stored
    assert (await db_session.execute(text(
        "SELECT count(*) FROM efhc_core.user_daily_report_state WHERE global_id=:gid"
    ), {"gid": gid})).scalar_one() == 0
