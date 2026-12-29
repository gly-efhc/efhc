from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from app.lib.time import utcnow
from app.services.admin import admin_panel_origin as origin
from app.services.admin import admin_panel_protective_service as protective


def _panel():
    now = utcnow()
    return SimpleNamespace(
        id=101, public_id="PNL-00000101", global_id=42,
        is_active=True, is_archived=False, archived_at=None,
        expires_at=now + timedelta(days=2), meta={},
    )


def _evidence(**changes):
    return {
        "op_type": "PANEL_CREATE", "global_id": 42, "owner_global_id": "42",
        "panels_created_ids": [101], "panels_public_ids": ["PNL-00000101"],
        "idempotency_key": "initial", "activation_source": "admin_user_ops",
        "admin_actor_global_id": 88, **changes,
    }


def test_initial_origin_survives_reactivation_and_duplicate_debit_legs():
    panel = _panel()
    panel.meta = {"activation_payment_split": {"source": "admin_dead_panel_reactivation"}}
    assert origin.classify_admin_origins([panel], [(42, _evidence()), (42, _evidence())]) == {101}


@pytest.mark.parametrize("rows", [
    [],
    [(42, _evidence(activation_source="user", admin_actor_global_id=None))],
    [(42, _evidence(activation_source=None))],
    [(42, _evidence(admin_actor_global_id=True))],
    [(42, _evidence(global_id=43))],
    [(43, _evidence())],
    [(42, _evidence(panels_public_ids=["PNL-00000102"]))],
    [(42, _evidence()), (42, _evidence(idempotency_key="conflict"))],
    [(42, _evidence()), (42, _evidence(activation_source="user"))],
])
def test_unknown_user_foreign_ambiguous_or_malformed_origin_denied(rows):
    panel = _panel()
    panel.meta = {"activation_source": "admin_user_ops", "admin_actor_global_id": 88}
    assert origin.classify_admin_origins([panel], rows) == set()


def _dead(panel):
    now = utcnow().isoformat()
    panel.is_active = False
    panel.meta = {
        "protectively_voided": True, "dead_state": "admin_protective_deactivation",
        "protectively_voided_at": now, "protectively_voided_by": 88,
        "protective_events": [{
            "op": "protective_deactivate", "idempotency_key": "reversal",
            "actor_global_id": 88, "at": now,
            "previous_lifecycle": {
                "is_active": True, "is_archived": False,
                "expires_at": panel.expires_at.isoformat(),
            },
        }],
    }


def test_only_unexpired_not_archived_protective_deactivation_recoverable():
    panel = _panel()
    assert origin.panel_lifecycle_eligible(panel, activate=False)
    assert not origin.panel_lifecycle_eligible(panel, activate=True)
    _dead(panel)
    assert origin.panel_lifecycle_eligible(panel, activate=True)
    assert not origin.panel_lifecycle_eligible(panel, activate=False)
    panel.is_archived = True
    assert not origin.panel_lifecycle_eligible(panel, activate=True)
    panel.is_archived = False
    panel.expires_at = utcnow() - timedelta(seconds=1)
    assert not origin.panel_lifecycle_eligible(panel, activate=True)


@pytest.mark.asyncio
async def test_bulk_lookup_once(monkeypatch):
    panel = _panel()
    other = _panel()
    other.id = 102
    other.public_id = "PNL-00000102"
    lookup = AsyncMock(return_value=SimpleNamespace(fetchall=lambda: [(42, _evidence())]))
    monkeypatch.setattr(origin.crud, "read_initial_activation_metadata", lookup)
    db = AsyncMock()
    assert await origin.load_admin_panel_origins(db, [panel, other]) == {101}
    lookup.assert_awaited_once_with(db, [42])


@pytest.mark.asyncio
@pytest.mark.parametrize("activate", [False, True])
async def test_direct_lifecycle_service_rejects_origin_before_financial_write(monkeypatch, activate):
    panel = _panel()
    if activate:
        _dead(panel)
    db = AsyncMock()
    monkeypatch.setattr(protective.crud, "read_panel_owner_global_id", AsyncMock(
        return_value=SimpleNamespace(scalar_one_or_none=lambda: 42)
    ))
    monkeypatch.setattr(protective, "_lock_panel", AsyncMock(return_value=panel))
    monkeypatch.setattr(protective, "_lock_user_state", AsyncMock())
    monkeypatch.setattr(protective, "checkpoint_user_energy_nocommit", AsyncMock())
    monkeypatch.setattr(protective, "load_admin_panel_origins", AsyncMock(return_value=set()))
    spend = AsyncMock()
    monkeypatch.setattr(protective.bank, "spend_user_to_bank_with_energy_nocommit", spend)
    operation = (
        protective.reactivate_dead_panel_nocommit if activate
        else protective.protectively_deactivate_panel_nocommit
    )
    with pytest.raises(protective.PanelProtectiveError) as caught:
        await operation(db, panel_id=101, admin=SimpleNamespace(global_id=88),
                        idempotency_key="attempt", reason="fixture")
    assert caught.value.code == "ADMIN_PANEL_ORIGIN_FORBIDDEN"
    spend.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("archived", [True, False])
async def test_direct_reactivation_denies_natural_archive_or_expiry(monkeypatch, archived):
    panel = _panel()
    _dead(panel)
    panel.is_archived = archived
    if not archived:
        panel.expires_at = utcnow() - timedelta(seconds=1)
    db = AsyncMock()
    monkeypatch.setattr(protective.crud, "read_panel_owner_global_id", AsyncMock(
        return_value=SimpleNamespace(scalar_one_or_none=lambda: 42)
    ))
    monkeypatch.setattr(protective, "_lock_panel", AsyncMock(return_value=panel))
    monkeypatch.setattr(protective, "_lock_user_state", AsyncMock())
    monkeypatch.setattr(protective, "load_admin_panel_origins", AsyncMock(return_value={101}))
    spend = AsyncMock()
    monkeypatch.setattr(protective.bank, "spend_user_to_bank_with_energy_nocommit", spend)
    with pytest.raises(protective.PanelProtectiveError) as caught:
        await protective.reactivate_dead_panel_nocommit(
            db, panel_id=101, admin=SimpleNamespace(global_id=88),
            idempotency_key="attempt", reason="fixture",
        )
    assert caught.value.code == "ADMIN_PANEL_REACTIVATION_NOT_ELIGIBLE"
    spend.assert_not_awaited()
