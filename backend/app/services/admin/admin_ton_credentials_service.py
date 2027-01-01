"""Owner-only credential replacement, with read-only probes."""
from __future__ import annotations

from datetime import datetime

from app.core.logging_core import remember_runtime_secret
from app.core.ton_provider_credentials import (
    TonCredential, TonCredentialError, encrypt_key,
    encryption_available,
    read_credential, validate_key,
)
from app.crud import ton_provider_credentials_crud as crud
from app.domain.ton_provider_schedule import Provider
from app.integrations.ton_sdk_evidence import masterchain_head_seqno
from app.integrations.ton_sdk_transport import (
    open_tonapi_reader, open_toncenter_reader,
)
from app.schemas.admin.admin_ton_credentials_schemas import (
    ProviderCredentialOut, TonCredentialsOut,
)
from sqlalchemy.ext.asyncio import AsyncSession


async def _probe(provider: Provider, api_key: str) -> bool:
    if not api_key:
        return False
    remember_runtime_secret(api_key)
    opener = (
        open_tonapi_reader if provider == "tonapi"
        else open_toncenter_reader
    )
    try:
        async with opener(
            network="mainnet", api_key=api_key, timeout=8.0,
        ) as reader:
            page = await reader.masterchain_head()
            masterchain_head_seqno(provider, page, network="mainnet")
        return True
    except Exception:
        # SDK errors can contain client authentication details.
        return False


async def read_status(
    db: AsyncSession, *, check: bool = False,
) -> TonCredentialsOut:
    present = await crud.storage_present(db)
    async def resolve(provider: Provider) -> TonCredential | None:
        try:
            return await read_credential(db, provider, present=present)
        except TonCredentialError:
            return None
    tonapi = await resolve("tonapi")
    center = await resolve("toncenter")
    # No SQL transaction remains open during provider network I/O.
    await db.rollback()

    async def view(
        provider: Provider, credential: TonCredential | None,
    ) -> ProviderCredentialOut:
        if credential is None:
            return ProviderCredentialOut(
                source="unavailable", configured=None, connected=None,
                updated_at=None,
            )
        connected = (
            await _probe(provider, credential.api_key)
            if check and credential.api_key else None
        )
        return ProviderCredentialOut(
            source=credential.source,
            configured=bool(credential.api_key),
            connected=connected, updated_at=credential.updated_at,
        )

    return TonCredentialsOut(
        editable=present and encryption_available(),
        tonapi=await view("tonapi", tonapi),
        toncenter=await view("toncenter", center),
    )


async def replace_key(
    db: AsyncSession, provider: Provider, api_key: str,
) -> ProviderCredentialOut:
    key = validate_key(api_key)
    remember_runtime_secret(key)
    if not await crud.storage_present(db):
        raise TonCredentialError("TON_CREDENTIAL_STORAGE_UNAVAILABLE")
    # Missing master fails before any network call or change.
    ciphertext = encrypt_key(provider, key)
    await db.rollback()
    if not await _probe(provider, key):
        raise TonCredentialError("TON_CREDENTIAL_CONNECTION_FAILED")
    updated: datetime = await crud.replace_credential(
        db, provider, ciphertext
    )
    await db.commit()
    return ProviderCredentialOut(
        source="override", configured=True, connected=True,
        updated_at=updated,
    )
