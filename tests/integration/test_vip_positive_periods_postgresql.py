"""Scheduler/registry/SQL projection integration in isolated PostgreSQL."""
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from app.crud import vip_registry_crud as registry
from app.crud.temporal_energy_projection import project_temporal_panel
from app.domain.temporal_energy import Interval, WalletPeriod, project_panel_delta
from app.services import vip_positive_periods_service as svc
from app.core.system_locks import get_rate_base_d8, get_rate_vip_d8

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_scheduler_periods_and_exact_cumulative_energy(
    db_clean, integration_session_factory, monkeypatch,
):
    t = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=20)
    owner, market, item = ("0:" + c * 64 for c in ("a", "b", "1"))
    window = Interval(t, t + timedelta(seconds=10))
    monkeypatch.setattr(svc, "get_settings", lambda: SimpleNamespace(
        TON_NETWORK="mainnet", TONCENTER_API_KEY="",
    ))

    async def evidence(**kwargs):
        assert len(kwargs["items"]) == 1
        assert kwargs["items"][0].nft_address == item
        assert kwargs["start"] == t
        return window, (
            WalletPeriod(owner, Interval(t, t + timedelta(seconds=4))),
            WalletPeriod(market, Interval(t + timedelta(seconds=4), window.end)),
        )

    monkeypatch.setattr(svc, "qualify_collection_window", evidence)
    async with integration_session_factory() as db:
        gid = (await db.execute(text(
            "INSERT INTO efhc_core.users (is_active) VALUES (TRUE) RETURNING global_id"
        ))).scalar_one()
        await db.execute(text(
            "INSERT INTO efhc_core.vip_wallet_binding_history "
            "(global_id,wallet_address,eligible_from) VALUES (:gid,:wallet,:start)"
        ), {"gid": gid, "wallet": owner, "start": t + timedelta(seconds=1)})
        await registry.stage_evidence(db, [{
            "nft_address": item, "nft_index": 0, "wallet_address": owner,
            "reported_real_owner": owner, "on_sale": False, "source": "snapshot",
            "tx_lt": 10, "tx_hash": None, "old_wallet_address": None,
            "effective_at": None, "observed_at": t, "superseded_at": None,
        }])
        for key, value in (
            (svc.BOOTSTRAP_KEY, {"kind": "prospective_binding_history", "completed_at": t.isoformat()}),
            (svc.OBSERVATION_KEY, {"kind": "observation_only", "observed_through": int(window.end.timestamp())}),
        ):
            await db.execute(text(
                "INSERT INTO efhc_core.app_settings (key,value) VALUES (:key,:value) "
                "ON CONFLICT (key) DO UPDATE SET value=excluded.value"
            ), {"key": key, "value": json.dumps(value)})
        await db.execute(text("DELETE FROM efhc_core.app_settings WHERE key=:key"),
                         {"key": svc.POSITIVE_PROGRESS_KEY})
        await db.commit()

        result = await svc.qualify_positive_periods(db)
        assert result["status"] == "positive_periods_persisted"
        assert result["periods_changed"] == 1
        assert not result["complete_collection_coverage"]
        await db.commit()

        periods = (await db.execute(text(
            "SELECT vip_from,vip_until,prefix_us FROM efhc_core.vip_periods "
            "WHERE global_id=:gid ORDER BY vip_from"
        ), {"gid": gid})).all()
        assert [tuple(row) for row in periods] == [
            (t + timedelta(seconds=1), t + timedelta(seconds=4), 0),
        ]
        baseline = Decimal("2.00000000")
        as_of = t + timedelta(seconds=10, microseconds=123456)
        result = await project_temporal_panel(
            db, global_id=gid, baseline_at=t, baseline_kwh=baseline,
            expires_at=t + timedelta(seconds=11), as_of=as_of,
        )
        expected = project_panel_delta(
            start=t, expires_at=t + timedelta(seconds=11), as_of=as_of,
            proven_vip=[Interval(t + timedelta(seconds=1), t + timedelta(seconds=4))],
            base_rate=Decimal(get_rate_base_d8()), vip_rate=Decimal(get_rate_vip_d8()),
        )
        assert result.generated_kwh == baseline + expected.kwh
        assert result.remainder == expected.remainder
        assert result.vip_microseconds == 3_000_000
        assert not (await db.execute(text(
            "SELECT is_vip FROM efhc_core.users WHERE global_id=:gid"
        ), {"gid": gid})).scalar_one()
        await db.rollback()
