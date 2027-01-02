"""Shared SDK reads for Watcher and exact TON recovery/verification."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import cast

from app.contracts.ton_watcher_contract import TonAPIEvent
from app.core.config_core import get_settings
from app.core.ton_provider_credentials import resolve_ton_provider_key
from app.domain.ton_provider_schedule import (
    Provider,
    ProviderPassBudget,
)
from app.integrations.ton_sdk_evidence import hash_bytes
from app.integrations.ton_sdk_provider_pass import (
    resolve_exact_incoming,
)
from app.integrations.ton_sdk_transport import (
    NetworkName,
    open_tonapi_reader,
    open_toncenter_reader,
)
from app.lib.ton_address import canonicalize_ton_address


@asynccontextmanager
async def open_provider_reader(
    provider: Provider, *, budget: ProviderPassBudget,
    interactive: bool = False,
):
    settings = get_settings()
    network = cast(NetworkName, settings.TON_NETWORK)
    key = await resolve_ton_provider_key(provider)
    opener = (
        open_tonapi_reader if provider == "tonapi"
        else open_toncenter_reader
    )
    options = {"interactive": True} if interactive else {}
    async with opener(
        network=network, api_key=key, budget=budget, **options
    ) as reader:
        yield reader


def configured_jetton_masters() -> dict[str, str]:
    settings = get_settings()
    return {
        "EFHC": canonicalize_ton_address(
            settings.EFHC_JETTON_MASTER_ADDRESS
        ),
        "USDT": canonicalize_ton_address(
            settings.USDT_JETTON_MASTER_ADDRESS
        ),
    }


async def lookup_exact_sdk_incoming(
    wallet: str,
    tx_hash: str,
    *,
    efhc_only: bool = False,
    budget: ProviderPassBudget | None = None,
    provider_only: Provider | None = None,
) -> TonAPIEvent | None:
    (
        'Return the independently proven receiver without rewriting '
        'its stored key.\n\n    A temporary read or proof failure is '
        'not a clean miss. A verified result\n    from one SDK can '
        'survive downtime of its peer. Conflicting results stay '
        'blocked.\n    '
    )
    try:
        hash_bytes(tx_hash)
    except (TypeError, ValueError):
        return None
    settings = get_settings()
    expected = (
        {
            "EFHC": canonicalize_ton_address(
                settings.EFHC_JETTON_MASTER_ADDRESS
            )
        }
        if efhc_only
        else configured_jetton_masters()
    )
    shared = budget is not None
    budget = budget or ProviderPassBudget.start()

    async def lookup(provider: Provider):
        async with open_provider_reader(
            provider, budget=budget
        ) as reader:
            return await resolve_exact_incoming(
                reader,
                provider=provider,
                network=settings.TON_NETWORK,
                wallet=wallet,
                masters=expected,
                tx_hash=tx_hash,
                budget=budget,
                jetton_only=efhc_only,
            )

    results: list[TonAPIEvent | BaseException | None]
    if provider_only is not None:
        if provider_only not in ('tonapi', 'toncenter'):
            raise ValueError('invalid selected provider')
        return await lookup(provider_only)
    if shared:
        results = []
        for provider in ("tonapi", "toncenter"):
            try:
                results.append(await lookup(provider))
            except Exception as exc:
                results.append(exc)
    else:
        results = await asyncio.gather(
            lookup("tonapi"),
            lookup("toncenter"),
            return_exceptions=True,
        )
    proven = [x for x in results if isinstance(x, TonAPIEvent)]
    if proven:
        if any(x != proven[0] for x in proven[1:]):
            raise ValueError("TON SDKs disagree on the exact receiver")
        return proven[0]
    for result in results:
        if isinstance(result, BaseException):
            raise result
    return None
