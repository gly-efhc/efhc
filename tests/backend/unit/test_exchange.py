import pytest

from app.services.exchange_service import (
    ExchangeDirectionForbidden,
    forbid_reverse_exchange,
)


@pytest.mark.smoke
def test_reverse_efhc_exchange_is_forbidden():
    with pytest.raises(ExchangeDirectionForbidden):
        forbid_reverse_exchange()
