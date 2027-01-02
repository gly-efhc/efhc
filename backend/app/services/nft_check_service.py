# backend/app/services/nft_check_service.py
# ======================================================================
# Проверка VIP по наличию NFT из канонической TON-коллекции в кошельке
# пользователя. Современный источник кошелька: wallet_bindings;
# users.ton_wallet больше не является источником ownership.
# Денежные операции не выполняются.
#
# Канон:
# - VIP = факт наличия NFT из TON_NFT_COLLECTION.
# - Авто-минтинг запрещён. Shop/покупка — отдельный процесс.
#
# Таблицы кэша/логов опциональны. Если их нет — сервис работает без них.
# ======================================================================

from __future__ import annotations

import asyncio

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, cast

from app.core.config_core import get_settings
from app.core.ton_provider_credentials import resolve_ton_provider_key
from app.core.ton_request_admission import (
    admit_provider_request, assert_http_ticket_current,
    httpx_header_fence, record_provider_failure, record_provider_response,
)
from app.core.database_core import get_session_factory
from app.core.logging_core import get_logger
from app.core.sql_aliases_core import canon_admin_table, canon_schema
from app.crud import nft_check_crud as crud
from app.crud import scheduler_maintenance_crud as progress_crud
from app.crud import vip_number_inventory_crud, vip_registry_crud
from app.domain.finance.ton_assets import (
    EFHC_VIP_NFT_COLLECTION_ADDRESS,
)
from app.integrations.ton_api_urls import ton_api_v2
from app.integrations.vip_collection_api import SnapshotItem
from app.lib.time import utcnow
from app.lib.ton_address import TonAddressError, parse_ton_address
from pydantic import BaseModel, Field
from sqlalchemy.engine import Result
from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)
S = get_settings()


# ======================================================================
# Конфигурация (.env)
# ======================================================================

SCHEMA_CORE: str = canon_schema(
    getattr(S, "DB_SCHEMA_CORE", "efhc_core") or "efhc_core",
)
SCHEMA_ADMIN: str = (
    getattr(S, "DB_SCHEMA_ADMIN", SCHEMA_CORE) or SCHEMA_CORE
)

TON_API_BASE: str = ton_api_v2(S.TON_API_BASE_URL)

TON_NFT_COLLECTION: str = EFHC_VIP_NFT_COLLECTION_ADDRESS
TON_ADMIN_NFT_IDS: tuple[str, ...] = tuple(
    str(value).strip()
    for value in (getattr(S, "TON_ADMIN_NFT_IDS", []) or [])
    if str(value).strip()
)

# TTL кэша (сек)
NFT_CACHE_TTL_SECONDS: int = int(
    getattr(S, "NFT_CACHE_TTL_SECONDS", 900) or 900
)

# Размер батча
VIP_CHECK_BATCH_SIZE: int = int(
    getattr(S, "NFT_CHECK_BATCH_SIZE", 500) or 500
)


# ======================================================================
# DTO
# ======================================================================


class NftAsset(BaseModel):
    """Упрощённое описание NFT из коллекции TON."""

    collection_address: str
    token_id: str
    item_address: str | None = None
    name: str | None = None
    verified: bool = False
    raw: dict[str, Any] | None = None


class NftWalletCheck(BaseModel):
    """Результат проверки одного active verified TON-кошелька."""

    ton_wallet: str
    vip_assets: list[NftAsset] = Field(default_factory=list)
    admin_assets: list[NftAsset] = Field(default_factory=list)
    all_assets: list[NftAsset] = Field(default_factory=list)
    source: str = Field(default="LIVE", description="LIVE | CACHE")


class NftCheckResult(BaseModel):
    """Агрегированный результат VIP/Admin NFT для одного global_id."""

    global_id: int
    ton_wallet: str
    is_vip: bool
    has_admin_nft: bool = False
    vip_assets: list[NftAsset] = Field(default_factory=list)
    admin_assets: list[NftAsset] = Field(default_factory=list)
    all_assets: list[NftAsset] = Field(default_factory=list)
    checked_at: datetime = Field(default_factory=utcnow)
    source: str = Field(default="LIVE", description="LIVE | CACHE")
    wallet_checks: list[NftWalletCheck] = Field(
        default_factory=list,
        exclude=True,
    )


class NftCheckError(RuntimeError):
    """Ошибка сервиса проверки NFT/VIP."""


@dataclass
class VipBatchStats:
    total: int
    changed: int


@dataclass(frozen=True)
class NftWalletCandidate:
    """Кандидат VIP/NFT batch sync из canonical wallet_bindings."""

    global_id: int
    wallet_address: str
    wallet_source: str


# ======================================================================
# HTTP helper (динамический импорт httpx)
# ======================================================================


async def _http_get_json(
    url: str,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """GET → JSON. Если httpx отсутствует — поднимаем NftCheckError."""
    try:
        import httpx  # type: ignore
    except Exception as exc:  # noqa: BLE001
        msg = (
            "Зависимость httpx не установлена. Добавьте "
            "'httpx[http2]' в зависимости."
        )
        raise NftCheckError(msg) from exc

    try:
        ticket = await admit_provider_request(
            "tonapi",
            authenticated=bool((headers or {}).get("Authorization")),
        )

        async def fence(request: Any) -> None:
            await assert_http_ticket_current(ticket)
            request.extensions["trace"] = httpx_header_fence(
                ticket, check=assert_http_ticket_current,
            )

        try:
            async with httpx.AsyncClient(
                timeout=15.0, http2=True,
                event_hooks={"request": [fence]},
            ) as client:
                r = await client.get(url, headers=headers, params=params)
        except BaseException:
            await asyncio.shield(record_provider_failure(ticket))
            raise
        await record_provider_response(
            "tonapi", r.status_code, r.headers.get("Retry-After"),
            ticket=ticket,
        )
        r.raise_for_status()
        return r.json()  # type: ignore[no-any-return]
    except Exception as exc:  # noqa: BLE001
        raise NftCheckError(f"Ошибка TON API: {type(exc).__name__}") from exc


# ======================================================================
# Кэш efhc_admin.nft_check_cache_ton (опционально)
# ======================================================================


class _Cache:
    @staticmethod
    async def _table_exists(db: AsyncSession) -> bool:
        """True, если таблица кэша существует."""
        r: Result = await crud.check_optional_table(
            db,
            {
                "schema": SCHEMA_ADMIN,
                "table": "nft_check_cache_ton",
            },
        )
        return r.fetchone() is not None

    @staticmethod
    async def try_read(
        db: AsyncSession,
        address: str,
    ) -> list[dict[str, Any]] | None:
        """Вернуть кэш, если он не просрочен; иначе None."""
        if not await _Cache._table_exists(db):
            return None

        min_ts = utcnow() - timedelta(
            seconds=NFT_CACHE_TTL_SECONDS,
        )
        r: Result = await crud.read_cached_assets(
            db,
            {
                "addr": address,
                "min_ts": min_ts,
            },
        )
        row = r.fetchone()
        if not row:
            return None
        assets = row.assets_json  # type: ignore[attr-defined]
        return assets  # type: ignore[no-any-return]

    @staticmethod
    async def write(
        db: AsyncSession,
        address: str,
        assets_json: list[dict[str, Any]],
    ) -> None:
        """Записать/обновить кэш. Если таблицы нет — пропустить."""
        if not await _Cache._table_exists(db):
            return

        await crud.write_cached_assets(
            db,
            {
                "addr": address,
                "assets": _json_dumps(assets_json),
            },
        )


# ======================================================================
# Основной сервис проверки NFT/VIP
# ======================================================================


class NftCheckService:
    """VIP проверки и массовая синхронизация users.is_vip."""

    @staticmethod
    async def get_wallets_for_user(
        db: AsyncSession,
        global_id: int,
    ) -> list[str]:
        (
            'Разрешить active verified TON wallet bindings '
            'пользователя.'
        )

        binding_result: Result = (
            await crud.read_verified_wallet_address(
                db, {"global_id": int(global_id)}
            )
        )
        wallets: list[str] = []
        seen: set[str] = set()
        for row in binding_result.fetchall():
            wallet = str(
                getattr(row, "wallet_address", "") or ""
            ).strip()
            if wallet and wallet not in seen:
                wallets.append(wallet)
                seen.add(wallet)
        return wallets

    @staticmethod
    async def get_wallet_for_user(
        db: AsyncSession,
        global_id: int,
    ) -> str | None:
        (
            'Совместимый resolver: вернуть первый канонический wallet '
            'source.'
        )

        wallets = await NftCheckService.get_wallets_for_user(
            db, global_id
        )
        return wallets[0] if wallets else None

    @staticmethod
    async def get_wallet_for_global_id(
        db: AsyncSession,
        global_id: int,
    ) -> str | None:
        (
            'Совместимый фасад канонического wallet resolver для '
            '``global_id``.'
        )

        gid = int(global_id)
        if gid < 1 or gid > 9_999_999_999:
            return None
        return await NftCheckService.get_wallet_for_user(db, gid)

    @staticmethod
    async def read_owned_vip_numbers(
        db: AsyncSession, global_id: int
    ) -> list[str]:
        (
            "Resolve current numbered VIP items across this owner's "
            'verified wallets.'
        )
        try:
            wallets = {
                parse_ton_address(wallet).raw
                for wallet in await (
                    NftCheckService
                    .get_wallets_for_user
                )(
                    db, global_id
                )
            }
            if not wallets:
                return []
            collection = parse_ton_address(TON_NFT_COLLECTION).raw
            numbers: set[str] = set()
            seen_items: set[str] = set()
            page_size = 100
            for wallet in sorted(wallets):
                for offset in range(0, 10_001, page_size):
                    page = await _read_ton_asset_page(
                        wallet,
                        {
                            "collection": collection,
                            "indirect_ownership": "false",
                            "limit": page_size,
                            "offset": offset,
                        },
                    )
                    for item in page:
                        number, item_address = _read_owned_vip_number(
                            item,
                            collection=collection,
                            wallet=wallet,
                        )
                        if (
                            item_address in seen_items
                            or number in numbers
                        ):
                            raise NftCheckError(
                                "Ambiguous VIP number ownership"
                            )
                        seen_items.add(item_address)
                        numbers.add(number)
                    if len(page) < page_size:
                        break
                else:
                    raise NftCheckError(
                        "VIP ownership page limit exceeded"
                    )
            current_wallets = {
                parse_ton_address(wallet).raw
                for wallet in await (
                    NftCheckService
                    .get_wallets_for_user
                )(
                    db, global_id
                )
            }
            if wallets != current_wallets:
                raise NftCheckError(
                    "Verified wallets changed during VIP lookup"
                )
        except TonAddressError as exc:
            raise NftCheckError(
                "Invalid TON address in VIP ownership lookup"
            ) from exc
        return sorted(numbers - {"0000"})

    @staticmethod
    async def check_user_vip(
        db: AsyncSession,
        global_id: int,
        force_refresh: bool = False,
    ) -> NftCheckResult | None:
        (
            'Current USER VIP from the central registry, without '
            'provider I/O.'
        )
        wallets = await NftCheckService.get_wallets_for_user(
            db, global_id
        )
        if not wallets:
            return None
        # Compatibility force_refresh is intentionally local, never a
        # TON call.
        _ = force_refresh
        snapshot = await crud.read_collection_vip_assets(
            db, {"gid": int(global_id)}
        )
        rows = snapshot.fetchall()
        assets = [
            NftAsset(
                collection_address=TON_NFT_COLLECTION,
                token_id=str(row.nft_index),
                item_address=row.nft_address,
                verified=True,
            )
            for row in rows
        ]
        return NftCheckResult(
            global_id=global_id,
            ton_wallet=wallets[0],
            is_vip=bool(assets),
            vip_assets=assets,
            all_assets=assets,
            source="REGISTRY",
        )

    @staticmethod
    async def check_admin_credential(
        db: AsyncSession,
        global_id: int,
        force_refresh: bool = False,
    ) -> NftCheckResult | None:
        """Independent Admin NFT credential verification, owner only."""
        from app.services.admin.admin_rbac import (
            EFHC_SUPERADMIN_GLOBAL_ID,
        )

        if (
            int(global_id) != EFHC_SUPERADMIN_GLOBAL_ID
            or not TON_ADMIN_NFT_IDS
        ):
            return None

        wallets = await NftCheckService.get_wallets_for_user(
            db, global_id
        )
        if not wallets:
            return None

        wallet_checks: list[NftWalletCheck] = []
        aggregate_all: list[NftAsset] = []
        aggregate_vip: list[NftAsset] = []
        aggregate_admin: list[NftAsset] = []

        for wallet in wallets:
            source = "LIVE"
            all_assets: list[NftAsset]
            if not force_refresh:
                cached = await _Cache.try_read(db, wallet)
                if cached is not None:
                    try:
                        if any(
                            not isinstance(asset, dict)
                            or "verified" not in asset
                            for asset in cached
                        ):
                            raise ValueError(
                                
                                    'legacy cache не содержит NFT '
                                    'verification state'
                                
                            )
                        all_assets = [
                            NftAsset(**asset) for asset in cached
                        ]
                        source = "CACHE"
                    except Exception:  # noqa: BLE001
                        all_assets = await _fetch_ton_assets(wallet)
                        await _Cache.write(
                            db,
                            wallet,
                            [
                                asset.model_dump()
                                for asset in all_assets
                            ],
                        )
                else:
                    all_assets = await _fetch_ton_assets(wallet)
                    await _Cache.write(
                        db,
                        wallet,
                        [asset.model_dump() for asset in all_assets],
                    )
            else:
                all_assets = await _fetch_ton_assets(wallet)
                await _Cache.write(
                    db,
                    wallet,
                    [asset.model_dump() for asset in all_assets],
                )

            vip_assets = _filter_vip_assets(
                all_assets,
                TON_NFT_COLLECTION,
            )
            admin_assets = _filter_admin_nft_assets(all_assets)
            wallet_checks.append(
                NftWalletCheck(
                    ton_wallet=wallet,
                    vip_assets=vip_assets,
                    admin_assets=admin_assets,
                    all_assets=all_assets,
                    source=source,
                )
            )
            aggregate_all.extend(all_assets)
            aggregate_vip.extend(vip_assets)
            aggregate_admin.extend(admin_assets)

        aggregate_source = (
            "CACHE"
            if wallet_checks
            and all(check.source == "CACHE" for check in wallet_checks)
            else "LIVE"
        )
        return NftCheckResult(
            global_id=global_id,
            ton_wallet=wallets[0],
            is_vip=bool(aggregate_vip),
            has_admin_nft=bool(aggregate_admin),
            vip_assets=aggregate_vip,
            admin_assets=aggregate_admin,
            all_assets=aggregate_all,
            checked_at=utcnow(),
            source=aggregate_source,
            wallet_checks=wallet_checks,
        )

    @staticmethod
    async def sync_users_is_vip(
        db: AsyncSession,
        global_ids: Sequence[int],
        force_refresh: bool = False,
        log_table: str = "vip_status_log",
        occupied_numbers: set[str] | None = None,
    ) -> dict[int, bool]:
        """Массово синхронизировать users.is_vip по списку global_id."""
        out: dict[int, bool] = {}
        for global_id in global_ids:
            try:
                res = await NftCheckService.check_user_vip(
                    db,
                    global_id,
                    force_refresh=force_refresh,
                )
                if res is None:
                    before = await _read_users_is_vip(db, global_id)
                    updated = await _write_users_is_vip(
                        db,
                        global_id,
                        False,
                    )
                    after = await _read_users_is_vip(db, global_id)
                    out[global_id] = bool(after)
                    changed = (
                        updated
                        and before is not None
                        and after is not None
                        and before != after
                    )
                    if changed:
                        await _try_write_vip_log(
                            db,
                            global_id,
                            old=before,
                            new=bool(after),
                            table=log_table,
                        )
                    continue

                for wallet_check in res.wallet_checks:
                    await _sync_admin_nft_wallet_state(
                        db,
                        ton_wallet_id=wallet_check.ton_wallet,
                        admin_assets=wallet_check.admin_assets,
                    )
                before = await _read_users_is_vip(db, global_id)
                updated = await _write_users_is_vip(
                    db,
                    global_id,
                    res.is_vip,
                )
                after = await _read_users_is_vip(db, global_id)
                out[global_id] = bool(after)
                if occupied_numbers is not None:
                    occupied_numbers.update(
                        _observed_owned_vip_numbers(res)
                    )
                    if any(
                        len(check.all_assets) >= 1000
                        for check in res.wallet_checks
                    ):
                        try:
                            occupied_numbers.update(
                                await (
                                    NftCheckService
                                    .read_owned_vip_numbers
                                )(
                                    db, global_id
                                )
                            )
                        except NftCheckError:
                            logger.warning(
                                (
                                    'Complete VIP number scan '
                                    'unavailable for global_id=%s'
                                ),
                                global_id,
                            )
                changed = (
                    updated
                    and before is not None
                    and after is not None
                    and before != after
                )
                if changed:
                    await _try_write_vip_log(
                        db,
                        global_id,
                        old=before,
                        new=bool(after),
                        table=log_table,
                    )
            except NftCheckError as exc:
                logger.warning(
                    "VIP check failed for global_id=%s: %s",
                    global_id,
                    exc,
                )
            except Exception as exc:  # noqa: BLE001
                logger.exception(
                    "VIP check unexpected error for global_id=%s: %s",
                    global_id,
                    exc,
                )
        return out


# ======================================================================
# Вспомогательные функции (SQL/TON API)
# ======================================================================


def _read_owned_vip_number(
    item: Any,
    *,
    collection: str,
    wallet: str,
) -> tuple[str, str]:
    if not isinstance(item, dict) or item.get("verified") is not True:
        raise NftCheckError("VIP collection membership is unverified")
    item_collection = item.get("collection")
    owner = item.get("owner")
    if (
        not isinstance(item_collection, dict)
        or parse_ton_address(item_collection.get("address")).raw
        != collection
        or not isinstance(owner, dict)
        or parse_ton_address(owner.get("address")).raw != wallet
    ):
        raise NftCheckError(
            "VIP item owner or collection is inconsistent"
        )
    metadata = item.get("metadata")
    attributes = (
        metadata.get("attributes")
        if isinstance(metadata, dict)
        else None
    )
    numbers: list[Any] = []
    if isinstance(attributes, list):
        numbers = [
            attr.get("value")
            for attr in attributes
            if isinstance(attr, dict)
            and attr.get("trait_type") == "NFT Number"
        ]
    if (
        len(numbers) != 1
        or not isinstance(numbers[0], str)
        or re.fullmatch(r"[0-9]{4}", numbers[0]) is None
    ):
        raise NftCheckError(
            "VIP NFT Number metadata is missing or ambiguous"
        )
    return numbers[0], parse_ton_address(item.get("address")).raw


def _observed_owned_vip_numbers(result: NftCheckResult) -> set[str]:
    (
        "Reuse this pass's wallet evidence without inferring ownership "
        'from NFT labels alone.'
    )
    numbers: set[str] = set()
    try:
        collection = parse_ton_address(TON_NFT_COLLECTION).raw
    except TonAddressError:
        return numbers
    for check in result.wallet_checks:
        try:
            wallet = parse_ton_address(check.ton_wallet).raw
        except TonAddressError:
            continue
        for asset in check.all_assets:
            try:
                number, _ = _read_owned_vip_number(
                    asset.raw, collection=collection, wallet=wallet
                )
            except (NftCheckError, TonAddressError):
                continue
            if number != "0000":
                numbers.add(number)
    return numbers


async def _read_ton_asset_page(
    address: str,
    params: dict[str, Any],
) -> list[Any]:
    data = await _read_ton_assets_payload(address, params, fresh=True)
    items = data.get("nft_items") if isinstance(data, dict) else None
    if not isinstance(items, list) or len(items) > params["limit"]:
        raise NftCheckError("Unexpected NFT ownership page")
    return items


async def _read_ton_assets_payload(
    address: str,
    params: dict[str, Any],
    *,
    fresh: bool = False,
) -> dict[str, Any]:
    key = await resolve_ton_provider_key("tonapi")
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    if fresh:
        headers["Cache-Control"] = "no-cache"
    url = f"{TON_API_BASE.rstrip('/')}/accounts/{address}/nfts"
    return await _http_get_json(url, headers=headers, params=params)


async def _fetch_ton_assets(address: str) -> list[NftAsset]:
    """Забрать NFT-активы для TON-адреса и нормализовать."""
    if not TON_NFT_COLLECTION:
        logger.warning(
            "TON_NFT_COLLECTION не задан — VIP будет всегда False."
        )

    data = await _read_ton_assets_payload(address, {"limit": 1000})

    items = data.get("nft_items") or data.get("nfts") or []
    out: list[NftAsset] = []

    for item in items:
        if not isinstance(item, dict):
            continue

        collection_obj = item.get("collection") or {}
        collection_addr = ""
        if isinstance(collection_obj, dict):
            collection_addr = str(collection_obj.get("address") or "")
        if not collection_addr:
            collection_addr = str(item.get("collection_address") or "")

        item_address = str(item.get("address") or "").strip() or None
        token_id = str(
            item.get("index")
            or item.get("token_id")
            or item.get("id")
            or item_address
            or ""
        )

        md = item.get("metadata")
        name = md.get("name") if isinstance(md, dict) else None
        if not isinstance(name, str):
            name = None

        if not collection_addr or not token_id:
            continue

        out.append(
            NftAsset(
                collection_address=collection_addr,
                token_id=token_id,
                item_address=item_address,
                name=name,
                verified=item.get("verified") is True,
                raw=item,
            )
        )

    return out


def _filter_vip_assets(
    assets: list[NftAsset],
    vip_collection: str,
) -> list[NftAsset]:
    """Фильтр по адресу целевой коллекции."""
    if not vip_collection:
        return []
    return [
        asset
        for asset in assets
        if asset.verified is True
        and asset.collection_address == vip_collection
    ]


def _admin_nft_id_for_asset(asset: NftAsset) -> str | None:
    """Вернуть точный NFT-item address, разрешённый через ENV."""
    configured = set(TON_ADMIN_NFT_IDS)
    if not configured:
        return None
    item_address = str(asset.item_address or "").strip()
    if item_address and item_address in configured:
        return item_address
    return None


def _filter_admin_nft_assets(
    assets: list[NftAsset],
) -> list[NftAsset]:
    """Найти специальные Admin NFT только внутри VIP-коллекции."""
    vip_assets = _filter_vip_assets(assets, TON_NFT_COLLECTION)
    return [
        asset
        for asset in vip_assets
        if _admin_nft_id_for_asset(asset) is not None
    ]


async def _sync_admin_nft_wallet_state(
    db: AsyncSession,
    *,
    ton_wallet_id: str,
    admin_assets: list[NftAsset],
) -> None:
    (
        'Синхронизировать вычисленный Admin NFT-доступ для кошелька.\n'
        '\n    ENV-список точных NFT-item address из TON_ADMIN_NFT_IDS '
        'является\n    источником полномочия. Таблица\n    '
        '``admin_nft_whitelist`` хранит только материализованный '
        'результат\n    последней штатной NFT-проверки и не '
        'используется для ручной выдачи\n    права доступа. Ошибка '
        'этого вспомогательного кэша не должна ломать VIP.\n    '
    )

    wallet = str(ton_wallet_id or "").strip()
    if not wallet:
        return

    matched_nft_id: str | None = None
    if admin_assets:
        matched_nft_id = _admin_nft_id_for_asset(admin_assets[0])

    try:
        async with db.begin_nested():
            if matched_nft_id is None:
                await crud.revoke_wallet_admin_nft(
                    db, {"ton_wallet_id": wallet}
                )
                return

            await crud.revoke_other_admin_nft(
                db,
                {
                    "ton_wallet_id": wallet,
                    "nft_id": matched_nft_id,
                },
            )

            await crud.upsert_admin_nft(
                db,
                {
                    "ton_wallet_id": wallet,
                    "nft_id": matched_nft_id,
                },
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Admin NFT materialization failed for wallet=%s: %s",
            wallet,
            exc,
        )


def _json_dumps(obj: Any) -> str:
    """Безопасный json.dumps для записи в БД."""
    try:
        import json

        return json.dumps(
            obj,
            ensure_ascii=False,
            separators=(",", ":"),
        )
    except Exception:  # noqa: BLE001
        return str(obj)


async def _read_users_is_vip(
    db: AsyncSession,
    global_id: int,
) -> bool | None:
    """Прочитать users.is_vip для global_id."""
    r: Result = await crud.read_vip_flag(db, {"global_id": global_id})
    row = r.fetchone()
    if not row or getattr(row, "is_vip", None) is None:
        return None
    return bool(row.is_vip)  # type: ignore[attr-defined]


async def _write_users_is_vip(
    db: AsyncSession,
    global_id: int,
    flag: bool,
) -> bool:
    (
        'Compatibility seam: the wallet scan cannot authorize account '
        'VIP.\n\n    Its flag remains a compatibility argument, not an '
        'entitlement source.\n    Only the indexed local collection '
        'registry decides current account VIP.\n    '
    )
    return bool(
        await vip_registry_crud.reconcile_registry_vip_status(
            db,
            global_id=int(global_id),
        )
    )


async def _try_write_vip_log(
    db: AsyncSession,
    global_id: int,
    old: bool | None,
    new: bool,
    table: str = "vip_status_log",
) -> None:
    """Записать лог изменения VIP, если таблица существует."""
    table = canon_admin_table(table)
    r: Result = await crud.check_vip_log_table(
        db, {"schema": SCHEMA_ADMIN, "table": table}
    )
    if r.fetchone() is None:
        return

    await crud.insert_vip_log(
        db,
        {"global_id": global_id, "old": old, "new": new},
        table=table,
    )


async def _clear_stale_vip_without_wallet_sources(
    db: AsyncSession,
) -> list[int]:
    (
        'Снять stale VIP через тот же checkpoint boundary для каждого '
        'owner.'
    )

    result: Result = await crud.read_stale_vip_owners(db)
    global_ids = [int(row.global_id) for row in result.fetchall()]
    updated: list[int] = []
    for global_id in global_ids:
        if await _write_users_is_vip(db, global_id, False):
            updated.append(global_id)
    return updated


# ======================================================================
# High-level сценарии
# ======================================================================


async def _fetch_wallet_candidates_batch(
    db: AsyncSession,
    *,
    offset: int,
    limit: int,
) -> list[NftWalletCandidate]:
    (
        'Вернуть canonical active verified wallet candidates без '
        'дублей.'
    )
    r: Result = await crud.read_wallet_candidates(
        db, {"off": int(offset), "lim": int(limit)}
    )
    candidates: list[NftWalletCandidate] = []
    for row in r.fetchall():
        wallet = str(row.wallet_address).strip()
        if not wallet:
            continue
        candidates.append(
            NftWalletCandidate(
                global_id=int(row.global_id),
                wallet_address=wallet,
                wallet_source=str(row.wallet_source),
            )
        )
    return candidates


async def _fetch_global_ids_with_wallet_batch(
    db: AsyncSession,
    *,
    offset: int,
    limit: int,
) -> list[int]:
    """Получить batch global_id через canonical wallet resolver."""
    candidates = await _fetch_wallet_candidates_batch(
        db,
        offset=offset,
        limit=limit,
    )
    return [c.global_id for c in candidates]


async def check_user_vip_once(
    db: AsyncSession,
    *,
    global_id: int,
    force_refresh: bool = False,
) -> NftCheckResult | None:
    """Проверить и синхронизировать одного пользователя."""
    try:
        res = await NftCheckService.check_user_vip(
            db,
            global_id,
            force_refresh=force_refresh,
        )
    except NftCheckError as exc:
        logger.warning(
            "check_user_vip_once: external error for global_id=%s: %s",
            global_id,
            exc,
        )
        return None
    except Exception as exc:  # noqa: BLE001
        logger.exception(
            (
                "check_user_vip_once: unexpected error "
                "for global_id=%s: %s"
            ),
            global_id,
            exc,
        )
        return None

    if res is None:
        before = await _read_users_is_vip(db, global_id)
        updated = await _write_users_is_vip(db, global_id, False)
        after = await _read_users_is_vip(db, global_id)
        if (
            updated
            and before is not None
            and after is not None
            and before != after
        ):
            await _try_write_vip_log(
                db,
                global_id,
                old=before,
                new=bool(after),
            )
        return None

    for wallet_check in res.wallet_checks:
        await _sync_admin_nft_wallet_state(
            db,
            ton_wallet_id=wallet_check.ton_wallet,
            admin_assets=wallet_check.admin_assets,
        )
    before = await _read_users_is_vip(db, global_id)
    updated = await _write_users_is_vip(db, global_id, res.is_vip)
    after = await _read_users_is_vip(db, global_id)
    if (
        updated
        and before is not None
        and after is not None
        and before != after
    ):
        await _try_write_vip_log(
            db,
            global_id,
            old=before,
            new=bool(after),
        )
    # Admin NFT observations are preserved; account status is canonical.
    return res.model_copy(update={"is_vip": bool(after)})


async def refresh_admin_credential(
    db: AsyncSession, *, force: bool = False
) -> NftCheckResult | None:
    (
        'Only the existing authorized Admin owner has an external '
        'credential check.'
    )
    from app.services.admin.admin_rbac import EFHC_SUPERADMIN_GLOBAL_ID

    result = await NftCheckService.check_admin_credential(
        db,
        EFHC_SUPERADMIN_GLOBAL_ID,
        force_refresh=force,
    )
    if result is not None:
        for wallet_check in result.wallet_checks:
            await _sync_admin_nft_wallet_state(
                db,
                ton_wallet_id=wallet_check.ton_wallet,
                admin_assets=wallet_check.admin_assets,
            )
    return result


async def refresh_collection_number_inventory(
    db: AsyncSession,
    *,
    snapshots: tuple[SnapshotItem, ...],
    observation: str,
) -> int:
    (
        'Publish stock from the same complete collection observation, '
        'without new I/O.'
    )

    async def read_candidates() -> dict[str, tuple[str, int, bool]]:
        return {
            row.nft_address: (
                row.wallet_address,
                int(row.tx_lt),
                bool(row.on_sale),
            )
            for row in (
                await crud.read_collection_number_candidates(db)
            ).fetchall()
        }

    async def read_observation() -> str | None:
        return cast(
            str | None,
            (
                await progress_crud.read_ton_provider_progress(
                    db,
                    vip_number_inventory_crud.OBSERVATION_KEY,
                )
            ).scalar_one_or_none(),
        )

    try:
        proof = json.loads(observation)
        if (
            proof.get("kind") != "observation_only"
            or proof.get("event_feed_checked") is not True
            or not snapshots
            or proof.get("items") != len(snapshots)
        ):
            raise NftCheckError("Incomplete collection observation")
    except (TypeError, ValueError, AttributeError) as exc:
        raise NftCheckError("Invalid collection observation") from exc
    candidates = {
        item.nft_address: (
            item.wallet_address,
            item.tx_lt,
            item.on_sale,
        )
        for item in snapshots
    }
    if len(candidates) != len(snapshots):
        raise NftCheckError("Duplicate collection metadata item")
    if (
        await read_observation() != observation
        or await read_candidates() != candidates
    ):
        raise NftCheckError("Collection number candidates changed")
    admin = vip_number_inventory_crud.admin_nft_addresses()
    numbers: set[str] = set()
    stock: dict[str, str] = {}
    occupied: set[str] = set()
    for item in snapshots:
        number = item.number
        if (
            item.number_status != "explicit"
            or not isinstance(number, str)
            or re.fullmatch(r"[0-9]{4}", number) is None
        ):
            raise NftCheckError(
                "VIP NFT Number metadata is missing or ambiguous"
            )
        if number in numbers:
            raise NftCheckError("Ambiguous VIP number ownership")
        numbers.add(number)
        if number == "0000":
            continue
        if (
            item.wallet_address
            == vip_number_inventory_crud.CUSTODY_WALLET
            and not item.on_sale
            and item.nft_address not in admin
        ):
            stock[number] = item.nft_address
        else:
            occupied.add(number)
    # Release the read transaction before taking the collection lock and
    # recheck the exact observation, ownership facts, and configured
    # Admin set.
    await db.rollback()
    if not await vip_registry_crud.try_collection_lock(db):
        raise NftCheckError("Collection number observation busy")
    if (
        await read_observation() != observation
        or await read_candidates() != candidates
    ):
        raise NftCheckError("Collection number candidates changed")
    if vip_number_inventory_crud.admin_nft_addresses() != admin:
        raise NftCheckError(
            "Collection Admin NFT configuration changed"
        )
    return await vip_number_inventory_crud.publish_stock(
        db,
        observation=observation,
        stock=stock,
        occupied=occupied,
    )


async def check_users_subset(
    db: AsyncSession,
    *,
    global_ids: list[int],
    force_refresh: bool = False,
) -> VipBatchStats:
    """Проверить список пользователей и посчитать изменения is_vip."""
    if not global_ids:
        return VipBatchStats(total=0, changed=0)

    total = 0
    changed = 0

    for global_id in global_ids:
        before = await _read_users_is_vip(db, global_id)
        res = await check_user_vip_once(
            db,
            global_id=global_id,
            force_refresh=force_refresh,
        )
        total += 1
        if before is None or res is None:
            continue
        after = await _read_users_is_vip(db, global_id)
        if after is not None and before != after:
            changed += 1

    return VipBatchStats(total=total, changed=changed)


async def check__all__users_once(
    db: AsyncSession,
    *,
    batch_size: int = VIP_CHECK_BATCH_SIZE,
    force_refresh: bool = False,
) -> dict[str, Any]:
    (
        'Local reconciliation of current VIP flags; never scans user '
        'wallets.'
    )
    _ = force_refresh
    if not 1 <= int(batch_size) <= 1000:
        raise ValueError("invalid registry VIP batch size")
    total = int((await crud.count_wallet_owners(db)).scalar() or 0)
    ready = bool(
        (await crud.read_collection_observation_ready(db)).scalar()
    )
    # Bounded changed-row batches, not per-user network requests.
    changed = 0
    batches = 0
    for _ in range(
        max(1, (total + int(batch_size) - 1) // int(batch_size) + 2)
    ):
        count = await vip_registry_crud.reconcile_registry_vip_status(
            db, batch_size=int(batch_size)
        )
        changed += count
        batches += 1
        if count < int(batch_size):
            break
    return {
        "total": total,
        "checked": total if ready else 0,
        "failed": 0 if ready else total,
        "changed": changed,
        "batches": batches,
        "stale_without_wallet": 0,
        "newly_occupied": 0,
    }


async def vip_health_snapshot(db: AsyncSession) -> dict[str, Any]:
    """Health-снимок canonical active verified wallet bindings."""
    row_all: Result = await crud.count_wallet_owners(db)
    row_vip: Result = await crud.count_vip_users(db)
    total_with_wallet = int(row_all.scalar() or 0)
    total_vip = int(row_vip.scalar() or 0)
    return {
        "with_wallet": total_with_wallet,
        "vip": total_vip,
        "collection": TON_NFT_COLLECTION or "",
    }


async def run_daily_vip_check() -> dict[str, Any]:
    """Обёртка планировщика: своя сессия и check__all__users_once."""
    session_factory = get_session_factory()
    async with session_factory() as db:
        stats = await check__all__users_once(
            db,
            batch_size=VIP_CHECK_BATCH_SIZE,
            force_refresh=False,
        )
        await db.commit()
        logger.info("VIP daily check finished: %s", stats)
        return stats


__all__ = [
    "NftAsset",
    "NftCheckResult",
    "NftCheckError",
    "NftCheckService",
    "check_user_vip_once",
    "_fetch_wallet_candidates_batch",
    "check_users_subset",
    "check__all__users_once",
    "vip_health_snapshot",
    "run_daily_vip_check",
]
