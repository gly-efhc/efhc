from decimal import Decimal

import pytest

from app.services.transactions_service import _available_from_total_exchanged


@pytest.mark.smoke
def test_available_energy_uses_exact_d8_and_never_becomes_negative():
    assert _available_from_total_exchanged(
        Decimal("10.00000001"), Decimal("9.99999999")
    ) == Decimal("0.00000002")
    assert _available_from_total_exchanged(
        Decimal("0.00000001"), Decimal("0.00000002")
    ) == Decimal("0")
