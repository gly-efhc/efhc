from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.services.shop_service import _order_rows_to_dto


@pytest.mark.smoke
def test_order_read_preserves_exact_payment_and_owner():
    paid_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    row = {
        "id": 1, "global_id": 10001, "status": "APPROVED",
        "memo": None, "tx_hash": None, "created_at": paid_at,
        "paid_at": paid_at, "quantity_efhc": Decimal("800.00000001"),
        "expected_amount": Decimal("800.00000001"),
        "extra": '{"payment_method":"EFHC","sku":"VIP_NFT"}',
    }
    order, = _order_rows_to_dto([row])
    assert (order.id, order.global_id, order.status) == (1, 10001, "APPROVED")
    assert order.paid_at == paid_at
    assert order.quantity_efhc == order.expected_amount == "800.00000001"
    assert order.payment_method == "EFHC"
    assert order.tx_hash is None
