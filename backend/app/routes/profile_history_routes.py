"""HTTP-контур единой истории профиля и серверного экспорта."""

from __future__ import annotations

import asyncio
import csv
import os
import re
import tempfile
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from app.core.database_core import db_session
from app.deps import normalize_idempotency_key
from app.identity.financial_owner import FinancialReadOwner
from app.identity.financial_read_dependency import (
    get_financial_read_owner,
)
from app.schemas.profile_history_schemas import (
    ProfileHistoryItemOut,
    ProfileHistoryPageOut,
)
from app.services.journal_export_delivery import (
    MAX_EXPORT_BYTES,
    ExportDeliveryRejected,
    ExportDeliveryUncertain,
    ExportFile,
    ExportRecipientUnavailable,
    ExportTooLarge,
    prepare_delivery_file,
    send_export_document,
    verified_export_recipient,
)
from app.services.journal_export_quota import (
    ExportBusy,
    ExportClaim,
    ExportFundsUnavailable,
    ExportPaymentRequired,
    claim_user_export,
    read_export_policy,
    transition_export_claim,
)
from app.services.profile_history_download import (
    ProfileExportDownloadStore,
)
from app.services.profile_history_service import (
    PROFILE_HISTORY_EXPORT_BATCH_SIZE,
    PROFILE_HISTORY_PAGE_SIZE,
    ProfileHistoryRecord,
    list_profile_history_page,
)
from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    Query,
    Request,
    status,
)
from fastapi.responses import JSONResponse, Response, StreamingResponse

router = APIRouter(prefix="/profile", tags=["profile-history"])

HistoryCategory = Literal[
    "all", "purchases", "exchange", "withdraw", "bonuses", "panels"
]
_WITHDRAW_EXPORT_HEADERS = [
    "request_id",
    "created_at",
    "amount_efhc",
    "recipient_address",
    "status",
]

_EXPORT_HEADERS = [
    "occurred_at",
    "source",
    "kind",
    "id",
    "status",
    "direction",
    "balance_type",
    "amount_efhc",
    "amount_asset",
    "asset",
    "reason",
    "recipient_address",
]
_EXPORT_MAX_ROWS = 100_000
_EXPORT_TIMEOUT_SEC = 120
_EXPORT_CONCURRENCY = asyncio.Semaphore(2)
_USER_PREPARE_GATE = asyncio.Semaphore(2)


def _wire_item(item: ProfileHistoryRecord) -> ProfileHistoryItemOut:
    return ProfileHistoryItemOut(
        id=item.id,
        source=item.source,
        kind=item.kind,
        occurred_at=item.occurred_at.astimezone(UTC).isoformat(),
        executed_at=item.executed_at.astimezone(UTC).isoformat()
        if item.executed_at is not None
        else None,
        panel_public_id=item.panel_public_id,
        status=item.status,
        direction=item.direction,
        balance_type=item.balance_type,
        amount_efhc=item.amount_efhc,
        amount_asset=item.amount_asset,
        asset=item.asset,
        reason=item.reason,
    )


@router.get(
    "/history",
    response_model=ProfileHistoryPageOut,
    summary=(
        'Единая история профиля: ровно один keyset stream по 50 '
        'операций'
    ),
)
async def profile_history(
    cursor: Annotated[str | None, Query()] = None,
    *,
    owner: Annotated[
        FinancialReadOwner,
        Depends(get_financial_read_owner),
    ],
) -> ProfileHistoryPageOut:
    try:
        async with db_session() as db:
            page = await list_profile_history_page(
                db,
                global_id=owner.global_id,
                cursor=cursor,
                page_size=PROFILE_HISTORY_PAGE_SIZE,
                include_panel_purchases=True,
            )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="PROFILE_HISTORY_CURSOR_INVALID",
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="PROFILE_HISTORY_UNAVAILABLE",
        ) from exc
    return ProfileHistoryPageOut(
        items=[_wire_item(item) for item in page.items],
        next_cursor=page.next_cursor,
        page_size=PROFILE_HISTORY_PAGE_SIZE,
    )


_SIGNED_D8_RE = re.compile(r"-?[0-9]+(?:\.[0-9]{1,8})?\Z")


def _csv_safe(value: object, *, amount: bool = False) -> str:
    raw = "" if value is None else str(value)
    # Financial D8 values are legitimate signed decimals, not CSV
    # formulas.
    # Keep them byte-for-byte; escape untrusted text and malformed
    # amounts.
    if amount and _SIGNED_D8_RE.fullmatch(raw):
        return raw
    if raw.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + raw
    return raw


def _row_values(
    item: ProfileHistoryRecord, category: HistoryCategory
) -> list[str]:
    if category == "withdraw":
        return [
            str(item.id),
            item.occurred_at.astimezone(UTC).isoformat(),
            item.amount_efhc or "",
            item.recipient_address or "",
            item.status or "",
        ]
    return [
        item.occurred_at.astimezone(UTC).isoformat(),
        item.source,
        item.kind,
        str(item.id),
        item.status or "",
        item.direction or "",
        item.balance_type or "",
        item.amount_efhc or "",
        item.amount_asset or "",
        item.asset or "",
        item.reason or "",
        item.recipient_address or "",
    ]


async def _history_batches(
    global_id: int,
    category: HistoryCategory,
) -> AsyncIterator[list[list[str]]]:
    """Читать историю page-by-page, закрывая DB session до file I/O."""
    cursor: str | None = None
    seen: set[str] = set()
    exported = 0
    while True:
        async with db_session() as db:
            page = await list_profile_history_page(
                db,
                global_id=global_id,
                cursor=cursor,
                page_size=PROFILE_HISTORY_EXPORT_BATCH_SIZE,
                category=category,
            )
        amount_columns = {2} if category == "withdraw" else {7, 8}
        batch = [
            [
                _csv_safe(value, amount=index in amount_columns)
                for index, value in enumerate(
                    _row_values(item, category)
                )
            ]
            for item in page.items
        ]
        exported += len(batch)
        if exported > _EXPORT_MAX_ROWS:
            raise RuntimeError("PROFILE_HISTORY_EXPORT_ROW_LIMIT")
        if batch:
            yield batch
        next_cursor = page.next_cursor
        if not next_cursor:
            break
        if next_cursor in seen:
            raise RuntimeError("PROFILE_HISTORY_EXPORT_CURSOR_LOOP")
        seen.add(next_cursor)
        cursor = next_cursor


def _make_temp_path(suffix: str) -> Path:
    fd, name = tempfile.mkstemp(prefix="efhc_history_", suffix=suffix)
    os.close(fd)
    return Path(name)


def _write_csv_header(path: Path, category: HistoryCategory) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\r\n")
        writer.writerow(
            _WITHDRAW_EXPORT_HEADERS
            if category == "withdraw"
            else _EXPORT_HEADERS
        )


def _append_csv_batch(path: Path, batch: list[list[str]]) -> None:
    with path.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\r\n")
        writer.writerows(batch)


async def _build_csv_export(
    global_id: int, category: HistoryCategory
) -> Path:
    path: Path | None = None
    async with _EXPORT_CONCURRENCY:
        try:
            async with asyncio.timeout(_EXPORT_TIMEOUT_SEC):
                path = await asyncio.to_thread(_make_temp_path, ".csv")
                await asyncio.to_thread(
                    _write_csv_header, path, category
                )
                async for batch in _history_batches(
                    global_id, category
                ):
                    await asyncio.to_thread(
                        _append_csv_batch, path, batch
                    )
                    if path.stat().st_size > MAX_EXPORT_BYTES:
                        raise ExportTooLarge("JOURNAL_EXPORT_TOO_LARGE")
                return path
        except BaseException:
            if path is not None:
                await asyncio.to_thread(path.unlink, missing_ok=True)
            raise


@router.get(
    "/history/export.csv", summary="CSV export общей истории профиля"
)
async def profile_history_csv(
    category: Annotated[HistoryCategory, Query()] = "all",
    *,
    owner: Annotated[
        FinancialReadOwner,
        Depends(get_financial_read_owner),
    ],
) -> StreamingResponse:
    file, claim = await _prepare_profile_file(
        owner.global_id, category, "csv"
    )
    return await _profile_file_response(
        file, claim, lambda: file.path.unlink(missing_ok=True)
    )


def _create_xlsx_book(category: HistoryCategory) -> tuple[Any, Any]:
    try:
        from openpyxl import Workbook
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("XLSX_EXPORT_UNAVAILABLE") from exc
    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet("Operations")
    sheet.append(
        _WITHDRAW_EXPORT_HEADERS
        if category == "withdraw"
        else _EXPORT_HEADERS
    )
    return workbook, sheet


def _append_xlsx_batch(sheet: Any, batch: list[list[str]]) -> None:
    for row in batch:
        sheet.append(row)


async def _build_xlsx_export(
    global_id: int, category: HistoryCategory
) -> Path:
    path: Path | None = None
    async with _EXPORT_CONCURRENCY:
        try:
            async with asyncio.timeout(_EXPORT_TIMEOUT_SEC):
                path = await asyncio.to_thread(_make_temp_path, ".xlsx")
                workbook, sheet = await asyncio.to_thread(
                    _create_xlsx_book, category
                )
                async for batch in _history_batches(
                    global_id, category
                ):
                    await asyncio.to_thread(
                        _append_xlsx_batch,
                        sheet,
                        batch,
                    )
                await asyncio.to_thread(workbook.save, path)
                return path
        except BaseException:
            if path is not None:
                await asyncio.to_thread(path.unlink, missing_ok=True)
            raise


@router.get(
    "/history/export.xlsx", summary="XLSX export общей истории профиля"
)
async def profile_history_xlsx(
    category: Annotated[HistoryCategory, Query()] = "all",
    *,
    owner: Annotated[
        FinancialReadOwner,
        Depends(get_financial_read_owner),
    ],
) -> StreamingResponse:
    file, claim = await _prepare_profile_file(
        owner.global_id, category, "xlsx"
    )
    return await _profile_file_response(file, claim, file.path.unlink)


_PROFILE_EXPORT_DOWNLOADS = ProfileExportDownloadStore()
_XLSX_MEDIA_TYPE = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
)


async def _prepare_profile_file(
    global_id: int,
    category: HistoryCategory,
    export_format: Literal["csv", "xlsx"],
    *,
    paid_confirmed: bool = False,
    request_key: str | None = None,
) -> tuple[ExportFile, ExportClaim]:
    if _USER_PREPARE_GATE.locked():
        raise HTTPException(
            status_code=429, detail="JOURNAL_EXPORT_BUSY"
        )
    async with _USER_PREPARE_GATE:
        return await _prepare_claimed_profile_file(
            global_id,
            category,
            export_format,
            paid_confirmed=paid_confirmed,
            request_key=request_key,
        )


async def _prepare_claimed_profile_file(
    global_id: int,
    category: HistoryCategory,
    export_format: Literal["csv", "xlsx"],
    *,
    paid_confirmed: bool = False,
    request_key: str | None = None,
) -> tuple[ExportFile, ExportClaim]:
    try:
        claim = await claim_user_export(
            global_id,
            paid_confirmed=paid_confirmed,
            request_key=request_key,
        )
    except ExportPaymentRequired as exc:
        raise HTTPException(
            status_code=402,
            detail={
                "code": "JOURNAL_EXPORT_PAYMENT_REQUIRED",
                "amount_efhc": "1.00000000",
                "next_free_at": exc.next_free_at.isoformat(),
            },
        ) from exc
    except ExportFundsUnavailable as exc:
        raise HTTPException(
            status_code=409, detail="JOURNAL_EXPORT_INSUFFICIENT_FUNDS"
        ) from exc
    except ExportBusy as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    path: Path | None = None
    try:
        path = await (
            _build_csv_export(global_id, category)
            if export_format == "csv"
            else _build_xlsx_export(global_id, category)
        )
        day = datetime.now(UTC).date().isoformat()
        filename = f"EFHC_{category}_{day}.{export_format}"
        media_type = (
            "text/csv; charset=utf-8"
            if export_format == "csv"
            else _XLSX_MEDIA_TYPE
        )
        file = await prepare_delivery_file(path, filename, media_type)
        return file, claim
    except BaseException as exc:
        if path is not None:
            path.unlink(missing_ok=True)
        await transition_export_claim(claim, "pending", "rejected")
        if isinstance(exc, ExportTooLarge):
            raise HTTPException(
                status_code=413, detail="JOURNAL_EXPORT_TOO_LARGE"
            ) from exc
        if isinstance(exc, asyncio.CancelledError):
            raise
        raise HTTPException(
            status_code=503, detail="PROFILE_HISTORY_EXPORT_UNAVAILABLE"
        ) from exc


def _profile_headers(file: ExportFile) -> dict[str, str]:
    return {
        "Content-Disposition": (
            'attachment; filename="'
            f"""{file.filename}"""
            '"'
        ),
        "Content-Length": str(file.path.stat().st_size),
        "Content-Type": file.media_type,
        "Cache-Control": "private, no-store",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
        "Access-Control-Allow-Origin": "https://web.telegram.org",
        "Accept-Ranges": "none",
    }


async def _profile_file_response(
    file: ExportFile, claim: ExportClaim, cleanup: Callable[[], None]
) -> StreamingResponse:
    try:
        headers = _profile_headers(file)
        handle = file.path.open("rb")
    except FileNotFoundError as exc:
        cleanup()
        await transition_export_claim(claim, "pending", "rejected")
        raise HTTPException(
            status_code=404,
            detail="PROFILE_HISTORY_DOWNLOAD_UNAVAILABLE",
        ) from exc
    if not await transition_export_claim(claim, "pending", "sending"):
        handle.close()
        cleanup()
        raise HTTPException(
            status_code=429, detail="JOURNAL_EXPORT_BUSY"
        )

    async def stream() -> AsyncIterator[bytes]:
        complete = False
        try:
            async with asyncio.timeout(240):
                while chunk := await asyncio.to_thread(
                    handle.read, 65536
                ):
                    yield chunk
                complete = True
        finally:
            handle.close()
            cleanup()
            # A cancelled transfer does not consume the quota; an
            # ambiguous
            # process crash leaves sending state, never a false success.
            await transition_export_claim(
                claim, "sending", "sent" if complete else "rejected"
            )

    return StreamingResponse(stream(), headers=headers)


@router.get(
    "/history/export-policy",
    summary="Read USER export price and next free date",
)
async def profile_history_export_policy(
    owner: Annotated[
        FinancialReadOwner,
        Depends(get_financial_read_owner),
    ],
) -> JSONResponse:
    free, next_free = await read_export_policy(owner.global_id)
    return JSONResponse(
        {
            "free": free,
            "amount_efhc": "0.00000000" if free else "1.00000000",
            "next_free_at": next_free.isoformat()
            if next_free
            else None,
        },
        headers={"Cache-Control": "private, no-store"},
    )


@router.post(
    "/history/export-ticket",
    summary="Prepare one private profile history download",
)
async def profile_history_export_ticket(
    export_format: Annotated[
        Literal["csv", "xlsx"],
        Query(alias="format"),
    ],
    category: Annotated[HistoryCategory, Query()] = "all",
    delivery: Annotated[
        Literal["browser", "telegram"] | None,
        Query(),
    ] = None,
    pay: Annotated[bool, Query()] = False,
    idempotency_key: Annotated[
        str | None,
        Header(alias="Idempotency-Key"),
    ] = None,
    *,
    owner: Annotated[
        FinancialReadOwner,
        Depends(get_financial_read_owner),
    ],
) -> JSONResponse:
    # An older cached client uses a native metadata GET followed by a
    # second GET.
    # It cannot be allowed to consume the new free entitlement on that
    # probe.
    if delivery is None:
        raise HTTPException(
            status_code=409,
            detail="JOURNAL_EXPORT_CLIENT_UPDATE_REQUIRED",
        )
    chat_id: int | None = None
    if delivery == "telegram":
        try:
            chat_id = await verified_export_recipient(owner.global_id)
        except ExportRecipientUnavailable as exc:
            raise HTTPException(
                status_code=409,
                detail="JOURNAL_EXPORT_TELEGRAM_REQUIRED",
            ) from exc
    key = normalize_idempotency_key(idempotency_key) if pay else None
    file, claim = await _prepare_profile_file(
        owner.global_id,
        category,
        export_format,
        paid_confirmed=pay,
        request_key=key,
    )
    headers = {
        "Cache-Control": "private, no-store",
        "Referrer-Policy": "no-referrer",
    }
    if delivery == "telegram":
        try:
            if chat_id is None or not await transition_export_claim(
                claim, "pending", "sending"
            ):
                raise HTTPException(
                    status_code=429, detail="JOURNAL_EXPORT_BUSY"
                )
            await send_export_document(owner.global_id, chat_id, file)
            if not await transition_export_claim(
                claim, "sending", "sent"
            ):
                raise ExportDeliveryUncertain(
                    "JOURNAL_EXPORT_TELEGRAM_UNCERTAIN"
                )
            return JSONResponse(
                {"delivery": "telegram", "filename": file.filename,
                 "paid": claim.paid},
                headers=headers,
            )
        except (
            ExportRecipientUnavailable,
            ExportDeliveryRejected,
        ) as exc:
            await transition_export_claim(claim, "sending", "rejected")
            raise HTTPException(
                status_code=409, detail=str(exc)
            ) from exc
        except (ExportDeliveryUncertain, asyncio.CancelledError) as exc:
            await transition_export_claim(claim, "sending", "uncertain")
            if isinstance(exc, asyncio.CancelledError):
                raise
            raise HTTPException(
                status_code=503,
                detail="JOURNAL_EXPORT_TELEGRAM_UNCERTAIN",
            ) from exc
        finally:
            file.path.unlink(missing_ok=True)
    try:
        ticket = _PROFILE_EXPORT_DOWNLOADS.issue(
            file.path, file.filename, file.media_type, claim=claim
        )
    except Exception as exc:
        file.path.unlink(missing_ok=True)
        await transition_export_claim(claim, "pending", "rejected")
        raise HTTPException(
            status_code=503, detail="PROFILE_HISTORY_EXPORT_UNAVAILABLE"
        ) from exc
    return JSONResponse(
        {"ticket": ticket, "filename": file.filename,
         "paid": claim.paid}, headers=headers
    )


@router.get(
    "/history/export-download",
    summary="Redeem one private profile history download",
)
@router.head("/history/export-download", include_in_schema=False)
async def profile_history_export_download(
    request: Request,
    ticket: Annotated[str, Query(min_length=43, max_length=43)],
) -> Response:
    grant = (
        _PROFILE_EXPORT_DOWNLOADS.lookup(ticket)
        if request.method == "HEAD"
        else _PROFILE_EXPORT_DOWNLOADS.redeem(ticket)
    )
    if grant is None or grant.claim is None:
        raise HTTPException(
            status_code=404,
            detail="PROFILE_HISTORY_DOWNLOAD_UNAVAILABLE",
            headers={"Cache-Control": "private, no-store"},
        )
    file = ExportFile(grant.path, grant.filename, grant.media_type)
    if request.method == "HEAD":
        return Response(headers=_profile_headers(file))
    return await _profile_file_response(
        file,
        grant.claim,
        lambda: _PROFILE_EXPORT_DOWNLOADS.release(ticket),
    )


__all__ = ["router"]
