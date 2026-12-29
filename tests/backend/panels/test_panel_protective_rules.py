from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from app.domain.panels_rules import (
    allocate_panel_payment_splits,
)
from app.services import transactions_service as tx


@pytest.mark.asyncio
@pytest.mark.parametrize("bonus,main,available", [
    ("0", "0", "0"),
    ("20", "30", "49.99999999"),
    ("0", "90", "9.99999999"),
])
async def test_panel_payment_rejects_a_d8_shortfall_before_writing(
    monkeypatch, bonus: str, main: str, available: str,
) -> None:
    db = AsyncMock()
    state = (Decimal(main), Decimal(bonus), Decimal(available), Decimal(0))
    monkeypatch.setattr(tx, "resolve_and_lock_financial_write_owner", AsyncMock(
        return_value=SimpleNamespace(global_id=42),
    ))
    monkeypatch.setattr(tx, "_find_log_by_idk", AsyncMock(return_value=None))
    monkeypatch.setattr(tx.crud, "lock_exchange_state", AsyncMock(
        return_value=SimpleNamespace(one=lambda: state),
    ))
    spend = AsyncMock()
    credit = AsyncMock()
    exchange = AsyncMock()
    monkeypatch.setattr(tx, "spend_user_to_bank_bonus_then__main__nocommit", spend)
    monkeypatch.setattr(tx, "credit_user_from_bank_nocommit", credit)
    monkeypatch.setattr(tx.crud, "write_exchanged_total", exchange)

    with pytest.raises(tx.InsufficientPanelCoverage):
        await tx.spend_user_to_bank_with_energy_nocommit(
            db, global_id=42, amount=Decimal("100"), reason="panel_activation",
            idempotency_key="panel-charge-fixture",
        )

    spend.assert_not_awaited()
    credit.assert_not_awaited()
    exchange.assert_not_awaited()
    db.commit.assert_not_awaited()


def test_batch_activation_split_детерминирован_правилом_bonus_first() -> None:
    splits = allocate_panel_payment_splits(
        panel_ids=[101, 102],
        spent_bonus=Decimal("130"),
        spent_main=Decimal("70"),
    )
    assert splits[101].bonus_part == Decimal("100.00000000")
    assert splits[101].main_part == Decimal("0.00000000")
    assert splits[102].bonus_part == Decimal("30.00000000")
    assert splits[102].main_part == Decimal("70.00000000")
