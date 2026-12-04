"""Transport-independent address contract for synthetic Genesis TEST wallets."""

from hashlib import sha256

PROJECT_WALLET_SOURCE = "GENESIS_PROJECT_WALLET"


def project_wallet_addresses(global_id: int) -> tuple[str, str, str]:
    gid = int(global_id)
    if not 3001 <= gid <= 4000:
        raise ValueError("GENESIS_GUEST_GID_REQUIRED")
    prefix = f"EFHC/Genesis/ProjectWallet/{gid}/".encode("ascii")
    addresses = ("0:" + sha256(prefix + slot).hexdigest() for slot in (b"1", b"2", b"3"))
    first, second, third = addresses
    return first, second, third
