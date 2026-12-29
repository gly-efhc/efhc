(
    'Transport-neutral watcher DTOs; historical names remain distinct '
    'until SDK cutover.'
)
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass
class TonAPIEvent:
    """
    Унифицированное событие для вотчера.

    Важно:
    - Для TON: asset="TON", amount=TON, amount_asset=TON.
    - Для jetton: asset="JETTON", jetton_master заполняется,
      amount_asset = jetton amount (в минимальных единицах).
    """

    tx_hash: str
    from_address: str
    to_address: str
    amount: Decimal  # TON (для совместимости)
    memo: str
    utime: int
    asset: str = "TON"
    jetton_master: str = ""
    amount_asset: Decimal = Decimal("0")


@dataclass
class IncomingTx:
    tx_hash: str
    from_address: str
    to_address: str
    amount: Decimal
    memo: str
    utime: int
    asset: str = "TON"
    jetton_master: str = ""
    amount_asset: Decimal = Decimal("0")
