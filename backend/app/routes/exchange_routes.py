# backend/app/routes/exchange_routes.py
# =====================================================================
# EFHC Bot — обмен kWh → EFHCm (1:1, только в одну сторону)
# Канон:
# • Только available_kwh → EFHCm.
# • Никаких EFHCm/EFHCb → kWh.
# • Денежные POST — Idempotency-Key (или client_nonce) через deps.
# • История — cursor-based (keyset), без OFFSET.
# • Ставки генерации живут в сервисах; роуты ничего не считают.
# =====================================================================

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from decimal import ROUND_DOWN, Decimal
from typing import Annotated, Any

from app.core.config_core import get_settings
from app.core.logging_core import get_logger
from app.deps import (
    decode_cursor,
    encode_cursor,
    get_db,
    require_idempotency_key,
)
from app.domain.finance.efhc_amounts import (
    EFHC_DECIMALS as EFHC_DECIMALS,
)
from app.identity.financial_owner import FinancialReadOwner
from app.identity.financial_read_dependency import (
    get_financial_read_owner,
)
from app.identity.idempotency_readthrough import (
    choose_idempotency_key_with_history,
)
from app.schemas.exchange_api_schemas import (
    ExchangeConvertIn,
    ExchangeConvertOut,
    ExchangeHistoryItem,
    ExchangeHistoryOut,
    ExchangePreviewOut,
)
from app.services.energy_service import (
    generate_energy_for_user as svc_generate_for_user,
)
from app.services.exchange_history_read_service import (
    list_exchange_history,
)
from app.services.exchange_service import (
    exchange_kwh_to_efhc as svc_exchange_kwh_to_efhc,
)
from app.services.exchange_service import (
    preview_exchange as svc_preview_exchange,
)
from fastapi import (
    APIRouter,
    Body,
    Depends,
    HTTPException,
    Query,
    Request,
    Response,
    status,
)
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)
settings = get_settings()
SCHEMA = getattr(settings, "DB_SCHEMA_CORE", "efhc_core")

Q8 = Decimal(1).scaleb(-EFHC_DECIMALS)


def d8(x: Any) -> Decimal:
    return Decimal(str(x)).quantize(Q8, rounding=ROUND_DOWN)


def _etag(payload: dict[str, Any]) -> str:
    raw = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


router = APIRouter(prefix="/exchange", tags=["exchange"])


@router.get(
    "/preview",
    response_model=ExchangePreviewOut,
    summary="Предпросмотр обмена kWh→EFHCm (без списаний)",
)
async def preview(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    fresh: Annotated[
        bool,
        Query(
            description=(
                'Идемпотентно догнать генерацию перед предпросмотром'
            ),
        ),
    ] = True,
    *,
    owner: Annotated[
        FinancialReadOwner,
        Depends(get_financial_read_owner),
    ],
) -> Response:
    if fresh:
        try:
            await svc_generate_for_user(
                db,
                global_id=int(owner.global_id),
            )
        except Exception:
            logger.warning(
                "preview: fresh generate failed global_id=%s",
                owner.global_id,
                exc_info=True,
            )

    try:
        p = await svc_preview_exchange(
            db,
            global_id=owner.global_id,
        )
    except Exception as err:
        logger.error(
            "preview: service error global_id=%s",
            owner.global_id,
            exc_info=True,
        )
        raise HTTPException(
            status_code=500,
            detail="Временная ошибка предпросмотра",
        ) from err

    payload = ExchangePreviewOut(
        ok=bool(p.ok),
        available_kwh=format(d8(p.available_kwh), "f"),
        max_exchangeable_kwh=format(d8(p.max_exchangeable_kwh), "f"),
        rate_kwh_to_efhc=format(d8(p.rate_kwh_to_efhc), "f"),
        detail=p.detail,
    ).model_dump()

    et = _etag(payload)
    inm = request.headers.get("If-None-Match")
    if inm and inm == et:
        return Response(
            status_code=status.HTTP_304_NOT_MODIFIED,
            headers={"ETag": et},
        )
    return JSONResponse(content=payload, headers={"ETag": et})


@router.post(
    "/convert",
    response_model=ExchangeConvertOut,
    summary="Обменять kWh→EFHCm (1:1). Idempotency-Key обязателен",
)
async def convert(
    body: Annotated[ExchangeConvertIn, Body()],
    db: Annotated[AsyncSession, Depends(get_db)],
    idk_digest: Annotated[str, Depends(require_idempotency_key)],
    owner: Annotated[
        FinancialReadOwner,
        Depends(get_financial_read_owner),
    ],
) -> ExchangeConvertOut:
    amount_kwh = d8(body.amount_kwh) if body.amount_kwh else None
    key = await choose_idempotency_key_with_history(
        db,
        canonical_key=(
            f"exchange:G{owner.global_id:010d}:{idk_digest}"
        ),
        legacy_key=(
            f"exchange:{owner.provider_tg_id}:{idk_digest}"
            if owner.provider_tg_id is not None
            else None
        ),
    )

    try:
        res = await svc_exchange_kwh_to_efhc(
            db,
            global_id=int(owner.global_id),
            amount_kwh=amount_kwh,
            idempotency_key=key.selected,
        )
    except HTTPException:
        raise
    except Exception as err:
        logger.error(
            "convert: service error global_id=%s",
            owner.global_id,
            exc_info=True,
        )
        raise HTTPException(
            status_code=500,
            detail="Ошибка обмена, попробуйте позже",
        ) from err

    return ExchangeConvertOut(
        ok=bool(res.ok),
        exchanged_kwh=format(d8(res.exchanged_kwh), "f"),
        credited_efhc=format(d8(res.credited_efhc), "f"),
        new_available_kwh=format(d8(res.new_available_kwh), "f"),
        new__main__balance=format(d8(res.new__main__balance), "f"),
        log_id=getattr(res, "log_id", None),
        detail=res.detail,
    )


@router.get(
    "/history",
    response_model=ExchangeHistoryOut,
    summary="История обменов пользователя (keyset pagination)",
)
async def history(
    db: Annotated[AsyncSession, Depends(get_db)],
    owner: Annotated[
        FinancialReadOwner,
        Depends(get_financial_read_owner),
    ],
    cursor: Annotated[
        str | None,
        Query(description="Курсор продолжения (из прошлого ответа)"),
    ] = None,
    limit: Annotated[
        int,
        Query(
            ge=1,
            le=200,
            description="Сколько записей вернуть (1..200)",
        ),
    ] = 50,
) -> ExchangeHistoryOut:
    ts_lt: int | None = None
    id_lt: int | None = None
    if cursor:
        try:
            payload = decode_cursor(cursor)
            ts_lt = int(payload["ts"])
            id_lt = int(payload["id"])
        except (ValueError, KeyError, TypeError) as err:
            raise HTTPException(
                status_code=400,
                detail="Некорректный cursor",
            ) from err

    fetched = await list_exchange_history(
        db,
        global_id=int(owner.global_id),
        limit=limit,
        ts_lt=ts_lt,
        id_lt=id_lt,
    )
    has_more = len(fetched) > limit
    items = fetched[:limit]

    out_items: list[ExchangeHistoryItem] = []
    for rec in items:
        rid = int(rec[0])
        rts: datetime = rec[1]
        amt = d8(rec[2])
        reason = str(rec[3])

        if rts.tzinfo is None:
            rts_iso = rts.replace(tzinfo=UTC).isoformat()
        else:
            rts_iso = rts.isoformat()

        out_items.append(
            ExchangeHistoryItem(
                id=rid,
                created_at=rts_iso,
                amount_kwh=format(amt, "f"),
                amount_efhc=format(amt, "f"),
                reason=reason,
            )
        )

    next_cur = None
    if has_more and items:
        last = items[-1]
        last_id = int(last[0])
        last_ts: datetime = last[1]
        if last_ts.tzinfo is None:
            last_ts = last_ts.replace(tzinfo=UTC)
        ts_unix = int(last_ts.timestamp())
        next_cur = encode_cursor({"ts": ts_unix, "id": last_id})

    return ExchangeHistoryOut(items=out_items, next_cursor=next_cur)


# Guard marker: detail="Доступ запрещён"
