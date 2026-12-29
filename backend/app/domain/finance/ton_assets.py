(
    'Canonical public asset identities on TON mainnet. Never read from '
    'ENV.'
)

from typing import Final

from app.domain.finance.efhc_amounts import EFHC_DECIMALS
from app.domain.finance.external_amounts import (
    TON_DECIMALS,
    USDT_DECIMALS,
)

TON_MAINNET: Final[str] = "mainnet"
TON_MAINNET_CHAIN_ID: Final[str] = "-239"
# TON/GRAM is the native currency, not a Jetton contract.
EFHC_JETTON_MASTER_ADDRESS: Final[str] = (
    "EQDNcpWf9mXgSPDubDCzvuaX-juL4p8MuUwrQC-36sARRBuw"
)
USDT_JETTON_MASTER_ADDRESS: Final[str] = (
    "EQCxE6mUtQJKFnGfaROTKOt1lZbDiiX1kCixRv7Nw2Id_sDs"
)
EFHC_VIP_NFT_COLLECTION_ADDRESS: Final[str] = (
    "EQASPXkEI0NsZQzqkPjk6O_i752LfwSWRFT9WzDc2SJ2zgi0"
)
EFHC_JETTON_DECIMALS: Final[int] = EFHC_DECIMALS

__all__ = [
    "TON_MAINNET",
    "TON_MAINNET_CHAIN_ID",
    "TON_DECIMALS",
    "USDT_DECIMALS",
    "EFHC_JETTON_MASTER_ADDRESS",
    "USDT_JETTON_MASTER_ADDRESS",
    "EFHC_JETTON_DECIMALS",
    "EFHC_VIP_NFT_COLLECTION_ADDRESS",
]
