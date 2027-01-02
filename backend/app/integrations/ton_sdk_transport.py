(
    'Read-only SDK transport for the Q1071 provider adapters.\n\n'
    'Upstream pages are not settlement evidence. The Watcher must not '
    'consume\nthese raw pages before provider-specific normalization '
    'and qualification.\n'
)

from __future__ import annotations

import asyncio
import math
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Literal, cast

import aiohttp
from app.domain.ton_provider_schedule import Provider, ProviderPassBudget
from app.core.ton_request_admission import (
    admit_provider_request, assert_http_ticket_current,
    record_provider_failure, record_provider_response,
)

NetworkName = Literal["mainnet", "testnet"]


def _network_id(network: NetworkName) -> int:
    if network != "mainnet":
        raise ValueError("TON Mainnet required")
    return -239


def _validate_timeout(timeout: float) -> None:
    if not math.isfinite(timeout) or not 0 < timeout <= 30.0:
        raise ValueError("TON SDK timeout must be positive and at most 30s")


async def _reject_redirect(
    session: aiohttp.ClientSession,
    context: Any,
    params: aiohttp.TraceRequestRedirectParams,
) -> None:
    # X-API-Key must not follow a redirect to another origin. Reject all
    # redirects rather than relying on the HTTP client's auth stripping.
    raise RuntimeError("TON provider redirect rejected")


def _trace_config(
    budget: ProviderPassBudget | None = None,
    credential_header: tuple[str, str] | None = None,
    *, provider: Provider | None = None, interactive: bool = False,
) -> aiohttp.TraceConfig:
    config = aiohttp.TraceConfig()
    config.on_request_redirect.append(_reject_redirect)
    if credential_header is not None:
        name, expected = credential_header

        async def ensure_auth(
            session: Any, context: Any, params: Any,
        ) -> None:
            if params.headers.get(name) != expected:
                raise RuntimeError("TON credential not attached")

        config.on_request_start.append(ensure_auth)
    if budget is not None:

        async def admit(
            session: Any, context: Any, params: Any
        ) -> None:
            budget.require_admission()

        # Before the HTTP request starts; does not cancel a request
        # already admitted.
        config.on_request_start.append(admit)
    if provider is not None:
        async def pace(session: Any, context: Any, params: Any) -> None:
            context.efhc_ticket = await admit_provider_request(
                provider, interactive=interactive,
                authenticated=credential_header is not None, budget=budget,
            )
            context.efhc_headers_seen = False

        async def before_headers(session: Any, context: Any, params: Any) -> None:
            # In pinned aiohttp this callback precedes header serialization.
            # Never reuse a permit for an implicit persistent-connection retry.
            if getattr(context, 'efhc_headers_seen', True):
                raise RuntimeError('TON HTTP request permit already used')
            ticket = getattr(context, 'efhc_ticket', None)
            if ticket is None:
                raise RuntimeError('TON HTTP request permit missing')
            await assert_http_ticket_current(ticket)
            context.efhc_headers_seen = True

        async def observe(session: Any, context: Any, params: Any) -> None:
            ticket = getattr(context, 'efhc_ticket', None)
            await record_provider_response(
                provider, params.response.status,
                params.response.headers.get("Retry-After"), ticket=ticket,
            )
            context.efhc_ticket = None

        async def failed(session: Any, context: Any, params: Any) -> None:
            ticket = getattr(context, 'efhc_ticket', None)
            if ticket is not None:
                await asyncio.shield(record_provider_failure(ticket))
                context.efhc_ticket = None

        config.on_request_start.append(pace)
        config.on_request_headers_sent.append(before_headers)
        config.on_request_end.append(observe)
        config.on_request_exception.append(failed)
    return config


def _raw_page(model: Any) -> dict[str, Any]:
    # Do not fill fields absent in the provider response with SDK
    # defaults.
    # Preserve atomic integers/strings; no display rounding or
    # inference.
    page = model.model_dump(mode="python", exclude_unset=True)
    if not isinstance(page, dict):
        raise ValueError("TON SDK response is not an object")
    return cast(dict[str, Any], page)


class TonapiSdkReader:
    """Cursor-based TonAPI read transport, using one open SDK client."""

    def __init__(self, client: Any) -> None:
        self._client = client

    async def jetton_wallet(
        self, owner: str, master: str
    ) -> dict[str, Any]:
        return _raw_page(
            await self._client.accounts.get_account_jetton_balance(
                account_id=owner,
                jetton_id=master,
            )
        )

    async def raw_masterchain_head(self) -> dict[str, Any]:
        page = await self._client.lite_server.get_raw_masterchain_info()
        if not isinstance(page, dict):
            raise ValueError("invalid raw masterchain response")
        return page

    async def raw_account_state(
        self, account: str, *, target_block: str
    ) -> dict[str, Any]:
        (
            'Raw proof candidate only; do not trust or interpret as an '
            'anchor.'
        )
        if not isinstance(target_block, str) or not target_block:
            raise ValueError("explicit target block required")
        page = await self._client.lite_server.get_raw_account_state(
            account_id=account,
            target_block=target_block,
        )
        if not isinstance(page, dict):
            raise ValueError("invalid raw account state response")
        return page

    async def masterchain_head(self) -> dict[str, Any]:
        return _raw_page(
            await self._client.blockchain.get_masterchain_head()
        )

    async def block(self, block_id: str) -> dict[str, Any]:
        return _raw_page(
            await self._client.blockchain.get_block(block_id=block_id)
        )

    async def block_transactions(self, block_id: str) -> dict[str, Any]:
        return _raw_page(
            await self._client.blockchain.get_block_transactions(
                block_id=block_id
            )
        )

    async def masterchain_blocks(self, seqno: int) -> dict[str, Any]:
        return _raw_page(
            await self._client.blockchain.get_masterchain_blocks(
                masterchain_seqno=seqno,
            )
        )

    async def historical_blocks(
        self, *, start_utime: int, end_utime: int
    ) -> dict[str, Any]:
        return _raw_page(
            await self._client.blockchain.get_reduced_blockchain_blocks(
                from_=start_utime,
                to=end_utime,
            )
        )

    async def exact_transaction(self, tx_hash: str) -> dict[str, Any]:
        from app.integrations.ton_sdk_evidence import hash_bytes

        return _raw_page(
            await self._client.blockchain.get_transaction(
                transaction_id=hash_bytes(tx_hash).hex(),
            )
        )

    async def transaction_by_external_message(
        self, message_hash: str
    ) -> dict[str, Any]:
        from app.integrations.ton_sdk_evidence import hash_bytes

        return _raw_page(
            await (
                self
                ._client
                .blockchain
                .get_transaction_by_message_hash
            )(
                msg_id=hash_bytes(message_hash).hex(),
            )
        )

    async def trace_by_transaction(
        self, tx_hash: str
    ) -> dict[str, Any]:
        from app.integrations.ton_sdk_evidence import hash_bytes

        response = await self._client.traces.get_trace(
            trace_id=hash_bytes(tx_hash).hex(),
        )
        return _raw_page(response)

    async def jetton_page(
        self,
        account: str,
        *,
        limit: int,
        before_lt: int | None = None,
    ) -> dict[str, Any]:
        response = (
            await self._client.accounts.get_account_jettons_history(
                account_id=account,
                limit=limit,
                before_lt=before_lt,
            )
        )
        return _raw_page(response)

    async def native_page(
        self,
        account: str,
        *,
        limit: int,
        before_lt: int | None = None,
    ) -> dict[str, Any]:
        response = (
            await self._client.blockchain.get_account_transactions(
                account_id=account,
                limit=limit,
                before_lt=before_lt,
                sort_order="desc",
            )
        )
        return _raw_page(response)


class ToncenterSdkReader:
    """Bounded-window TON Center indexed read transport."""

    def __init__(self, client: Any) -> None:
        self._client = client

    async def nft_items_page(
        self, collection: str, *, limit: int, offset: int
    ) -> dict[str, Any]:
        return _raw_page(
            await self._client.v3.nfts.get_nft_items(
                collection_address=[collection],
                limit=limit,
                offset=offset,
            )
        )

    async def nft_transfer_actions(
        self, tx_hash: str
    ) -> dict[str, Any]:
        (
            'Read the provider-decoded NFT actions for the supplied '
            'transaction ID.'
        )
        page = await self.trace_by_transaction(
            tx_hash, include_actions=True
        )
        return {
            "actions": [
                action
                for trace in page.get("traces") or []
                if isinstance(trace, dict)
                for action in trace.get("actions") or []
            ]
        }

    async def nft_transfers_page(
        self,
        collection: str,
        *,
        limit: int,
        offset: int,
        start_utime: int,
        end_utime: int,
    ) -> dict[str, Any]:
        return _raw_page(
            await self._client.v3.nfts.get_nft_transfers(
                collection_address=collection,
                limit=limit,
                offset=offset,
                start_utime=start_utime,
                end_utime=end_utime,
                sort="asc",
            )
        )

    async def jetton_wallet(
        self, owner: str, master: str
    ) -> dict[str, Any]:
        return _raw_page(
            await self._client.v3.jettons.get_jetton_wallets(
                owner_address=[owner],
                jetton_address=[master],
                limit=2,
                offset=0,
            )
        )

    async def historical_account_state(
        self, account: str, *, seqno: int
    ) -> dict[str, Any]:
        (
            'Node-reported historical state, not an authenticated '
            'Merkle proof.'
        )
        if type(seqno) is not int or seqno <= 0:
            raise ValueError(
                "explicit historical masterchain seqno required"
            )
        return _raw_page(
            await self._client.v2.accounts.get_address_information(
                address=account,
                seqno=seqno,
            )
        )

    async def indexed_account_state(
        self, account: str
    ) -> dict[str, Any]:
        (
            'Current indexed state, never sufficient for a historical '
            'anchor.'
        )
        return _raw_page(
            await self._client.v3.accounts.get_account_states(
                address=[account],
                include_boc=True,
            )
        )

    async def masterchain_head(self) -> dict[str, Any]:
        return _raw_page(
            await self._client.v3.blockchain.get_masterchain_info()
        )

    async def masterchain_member_block(
        self, ref: dict[str, Any], seqno: int
    ) -> dict[str, Any]:
        return await self._indexed_blocks(
            workchain=ref["workchain"],
            shard=ref["shard"],
            seqno=ref["seqno"],
            mc_seqno=seqno,
            limit=2,
            offset=0,
        )

    async def _indexed_blocks(self, **filters: Any) -> dict[str, Any]:
        return _raw_page(
            await self._client.v3.blockchain.get_blocks(**filters)
        )

    async def historical_masterchain_blocks(
        self,
        *,
        start_utime: int | None = None,
        end_utime: int | None = None,
    ) -> dict[str, Any]:
        if start_utime is not None and end_utime is None:
            return await self._indexed_blocks(
                workchain=-1,
                start_utime=start_utime,
                limit=8,
                offset=0,
                sort="asc",
            )
        if end_utime is not None and start_utime is None:
            return await self._indexed_blocks(
                workchain=-1,
                end_utime=end_utime,
                limit=1,
                offset=0,
                sort="desc",
            )
        raise ValueError("one historical masterchain boundary required")

    async def historical_masterchain_block(
        self, seqno: int
    ) -> dict[str, Any]:
        return await self._indexed_blocks(
            workchain=-1,
            shard="8000000000000000",
            seqno=seqno,
            limit=2,
            offset=0,
        )

    async def historical_shard_interval(
        self, seqno: int, *, limit: int
    ) -> dict[str, Any]:
        return await self._indexed_blocks(
            workchain=0,
            shard="8000000000000000",
            mc_seqno=seqno,
            limit=limit,
            offset=0,
        )

    async def historical_shard_block(
        self, seqno: int
    ) -> dict[str, Any]:
        return await self._indexed_blocks(
            workchain=0,
            shard="8000000000000000",
            seqno=seqno,
            limit=2,
            offset=0,
        )

    async def historical_shard_transactions(
        self, seqno: int, *, limit: int
    ) -> dict[str, Any]:
        return await self._indexed_transactions(
            workchain=0,
            shard="8000000000000000",
            seqno=seqno,
            limit=limit,
            offset=0,
        )

    async def _historical_wallet_getter(
        self, account: str, *,
        method: Literal["get_public_key", "get_wallet_address"],
        stack: list[list[str]], seqno: int,
    ) -> dict[str, Any]:
        # Only the two fixed callers below choose the read method.
        if method not in {"get_public_key", "get_wallet_address"}:
            raise ValueError("unreviewed wallet getter")
        return _raw_page(
            await self._client.v2.runmethod.run_get_method(
                address=account, method=method, stack=stack, seqno=seqno,
            )
        )

    async def wallet_proof_public_key(
        self, account: str, *, seqno: int,
    ) -> dict[str, Any]:
        """Read only the reviewed WalletTg getter at a pinned masterchain."""
        if type(seqno) is not int or seqno <= 0:
            raise ValueError("explicit historical masterchain seqno required")
        return await self._historical_wallet_getter(
            account, method="get_public_key", stack=[], seqno=seqno,
        )

    async def historical_jetton_wallet(
        self,
        master: str,
        owner_slice: str,
        *,
        seqno: int,
    ) -> dict[str, Any]:
        return await self._historical_wallet_getter(
            master, method="get_wallet_address",
            stack=[["tvm.Slice", owner_slice]], seqno=seqno,
        )

    async def exact_transaction(self, tx_hash: str) -> dict[str, Any]:
        import base64

        from app.integrations.ton_sdk_evidence import hash_bytes

        encoded = base64.b64encode(hash_bytes(tx_hash)).decode("ascii")
        return await self._indexed_transactions(
            hash=encoded,
            limit=2,
            offset=0,
        )

    async def transactions_in_account_block(
        self, account: str, ref: dict[str, Any]
    ) -> dict[str, Any]:
        return await self._indexed_transactions(
            account=[account], workchain=ref["workchain"],
            shard=ref["shard"], seqno=ref["seqno"], limit=1000, offset=0,
        )

    async def _indexed_transactions(
        self, **filters: Any
    ) -> dict[str, Any]:
        return _raw_page(
            await self._client.v3.blockchain.get_transactions(**filters)
        )

    async def transaction_by_external_message(
        self, message_hash: str
    ) -> dict[str, Any]:
        from app.integrations.ton_sdk_evidence import hash_bytes

        return _raw_page(
            await
            self._client.v3.blockchain.get_transactions_by_message(
                msg_hash=hash_bytes(message_hash).hex(),
                direction="in",
                limit=2,
                offset=0,
            )
        )

    async def trace_by_transaction(
        self, tx_hash: str, *, include_actions: bool = False
    ) -> dict[str, Any]:
        return await self._trace_request(
            [tx_hash], include_actions=include_actions, limit=2,
        )

    async def traces_by_transactions(
        self, tx_hashes: list[str]
    ) -> dict[str, Any]:
        return await self._trace_request(
            tx_hashes, include_actions=False, limit=1000,
        )

    async def _trace_request(
        self, hashes: list[str], *, include_actions: bool, limit: int
    ) -> dict[str, Any]:
        import base64

        from app.integrations.ton_sdk_evidence import hash_bytes

        encoded = list(dict.fromkeys(
            base64.b64encode(hash_bytes(value)).decode("ascii")
            for value in hashes
        ))
        if not 1 <= len(encoded) <= 1000:
            raise ValueError("invalid trace batch")
        response = await self._client.v3.actions.get_traces(
            tx_hash=encoded,
            include_actions=include_actions,
            limit=limit,
            offset=0,
        )
        return _raw_page(response)

    async def jetton_page(
        self,
        account: str,
        *,
        limit: int,
        offset: int,
        start_utime: int,
        end_utime: int,
        start_lt: int | None = None,
        end_lt: int | None = None,
    ) -> dict[str, Any]:
        bounds = {
            k: v
            for k, v in (("start_lt", start_lt), ("end_lt", end_lt))
            if v is not None
        }
        response = await self._client.v3.jettons.get_jetton_transfers(
            # Omitting the optional direction requests both incoming and
            # outgoing history.
            owner_address=[account],
            limit=limit,
            offset=offset,
            start_utime=start_utime,
            end_utime=end_utime,
            sort="desc",
            **bounds,
        )
        return _raw_page(response)

    async def native_page(
        self,
        account: str,
        *,
        limit: int,
        offset: int,
        start_utime: int,
        end_utime: int,
        start_lt: int | None = None,
        end_lt: int | None = None,
    ) -> dict[str, Any]:
        bounds = {
            k: v
            for k, v in (("start_lt", start_lt), ("end_lt", end_lt))
            if v is not None
        }
        response = await self._client.v3.blockchain.get_transactions(
            account=[account],
            limit=limit,
            offset=offset,
            start_utime=start_utime,
            end_utime=end_utime,
            sort="desc",
            **bounds,
        )
        return _raw_page(response)


@asynccontextmanager
async def open_tonapi_reader(
    *,
    network: NetworkName,
    api_key: str,
    timeout: float = 20.0,
    budget: ProviderPassBudget | None = None,
    interactive: bool = False,
) -> AsyncIterator[TonapiSdkReader]:
    (
        'Open a provider-specific read session; no custom origin or '
        'fallback.'
    )
    network_id = _network_id(network)
    _validate_timeout(timeout)
    # Dependencies are imported only when this candidate path is
    # invoked.
    # Activation requires a qualified shared runtime lock.
    from pytonapi.rest import TonapiRestClient
    from pytonapi.types import Network

    async with (
        aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=timeout),
            headers=(
                {"Authorization": f"Bearer {api_key}"}
                if api_key else {}
            ),
            trace_configs=[_trace_config(
                budget,
                ("Authorization", f"Bearer {api_key}")
                if api_key else None,
                provider="tonapi", interactive=interactive,
            )],
        ) as session,
        TonapiRestClient(
            network=Network(network_id),
            api_key=api_key,
            timeout=timeout,
            session=session,
            retry_policy=None,
        ) as client,
    ):
        yield TonapiSdkReader(client)


@asynccontextmanager
async def open_toncenter_reader(
    *,
    network: NetworkName,
    api_key: str,
    timeout: float = 20.0,
    budget: ProviderPassBudget | None = None,
    interactive: bool = False,
) -> AsyncIterator[ToncenterSdkReader]:
    (
        'Open an isolated TON Center SDK session with its own '
        'credential.'
    )
    network_id = _network_id(network)
    _validate_timeout(timeout)
    from toncenter.rest import ToncenterRestClient
    from toncenter.types import Network

    async with (
        aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=timeout),
            headers={"X-API-Key": api_key} if api_key else {},
            trace_configs=[_trace_config(
                budget, ("X-API-Key", api_key) if api_key else None,
                provider="toncenter", interactive=interactive,
            )],
        ) as session,
        ToncenterRestClient(
            network=Network(network_id),
            api_key=api_key,
            timeout=timeout,
            session=session,
            retry_policy=None,
        ) as client,
    ):
        yield ToncenterSdkReader(client)
