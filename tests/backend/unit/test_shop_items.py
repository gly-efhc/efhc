from decimal import Decimal

import pytest

from app.services.shop_service import _normalize_shop_internal_price


@pytest.mark.smoke
def test_shop_internal_price_preserves_exact_d8():
    assert _normalize_shop_internal_price("800.00000001") == Decimal("800.00000001")
    with pytest.raises(ValueError, match="SHOP_PRICE_D8_REQUIRED"):
        _normalize_shop_internal_price("800.000000001")
    with pytest.raises(ValueError, match="SHOP_PRICE_INVALID"):
        _normalize_shop_internal_price("-0.01")
