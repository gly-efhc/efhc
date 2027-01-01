# backend/app/routes/admin_logs_routes.py
# ======================================================================
# Админские логи EFHC Bot.
#
# UI:
# GET /admin/logs/transfers принимает:
# global_id, reason, limit и cursor.
# - Task service traces are visible to admins through reason=task_bonus
#   transfer-log filtering, not through a public /tasks history surface.
#
# Канон:
# - require_admin
# - курсорная пагинация (SSOT encode_cursor/decode_cursor)
# ======================================================================

from __future__ import annotations

import asyncio
import csv
import os
import tempfile
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from app.deps import decode_cursor_or_400, get_db, require_admin
from app.identity.api_contract import ApiExternalGlobalId
from app.schemas.admin.admin_transfer_log_schemas import (
    TransferLogsOut,
)
from app.services.admin.admin_economy_monthly_export import (
    MonthlyEconomyUnavailable,
)
from app.services.admin.admin_log_export_service import (
    AdminLogExportScope,
    export_headers,
    iter_admin_log_export,
)
from app.services.admin.admin_native_log_export import (
    DOWNLOADS,
    AdminNativeExportRequest,
    ExportCapacityError,
    build_native_admin_export,
)
from app.services.admin.admin_transfer_log_service import list_transfers
from app.services.journal_export_delivery import (
    ExportDeliveryRejected,
    ExportDeliveryUncertain,
    ExportRecipientUnavailable,
    ExportTooLarge,
    prepare_delivery_file,
    send_export_document,
    verified_export_recipient,
)
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    Request,
    status,
)
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    Response,
    StreamingResponse,
)
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.background import BackgroundTask

router = APIRouter(prefix="/admin/logs", tags=["admin:logs"])


def _parse_iso_dt(value: str) -> datetime:
    # decode_cursor хранит dt как isoformat().
    # Вариант с "Z" допускаем.
    s = (value or "").strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(s)
    except ValueError as err:
        raise HTTPException(
            status_code=400,
            detail="cursor created_at invalid",
        ) from err


@router.get("/transfers", response_model=TransferLogsOut)
async def admin_logs_transfers(
    global_id: Annotated[ApiExternalGlobalId | None, Query()] = None,
    reason: Annotated[str, Query(max_length=64)] = "",
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    cursor: Annotated[str | None, Query(max_length=512)] = None,
    *,
    ctx: Annotated[Any, Depends(require_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> TransferLogsOut:
    before = None
    if cursor:
        payload = decode_cursor_or_400(cursor)
        c_created = payload.get("created_at")
        c_id = payload.get("id")
        if not c_created or c_id is None:
            raise HTTPException(
                status_code=400,
                detail="cursor payload missing created_at/id",
            )
        before = (_parse_iso_dt(str(c_created)), int(c_id))
    return await list_transfers(
        db,
        global_id=global_id,
        reason=reason,
        limit=limit,
        before=before,
    )


_ADMIN_EXPORT_TIMEOUT_SEC = 900
_ADMIN_EXPORT_CONCURRENCY = asyncio.Semaphore(2)

AdminLogExportRows = Literal["100", "1000", "100000", "1000000", "all"]


def _export_row_limit(rows: AdminLogExportRows) -> int | None:
    if rows == "all":
        return None
    return int(rows)


def _csv_safe(value: object) -> str:
    text_value = str(value if value is not None else "")
    if text_value.startswith(("=", "+", "-", "@")):
        return "'" + text_value
    return text_value


def _delete_export(path: str) -> None:
    Path(path).unlink(missing_ok=True)


def _make_export_path(suffix: str) -> Path:
    fd, name = tempfile.mkstemp(prefix="efhc_admin_log_", suffix=suffix)
    os.close(fd)
    return Path(name)


async def _build_admin_csv(
    scope: AdminLogExportScope,
    *,
    row_limit: int | None,
    global_id: int | None = None,
) -> Path:
    path: Path | None = None
    async with _ADMIN_EXPORT_CONCURRENCY:
        try:
            async with asyncio.timeout(_ADMIN_EXPORT_TIMEOUT_SEC):
                path = await asyncio.to_thread(
                    _make_export_path, ".csv"
                )
                with path.open(
                    "w", encoding="utf-8-sig", newline=""
                ) as handle:
                    csv.writer(handle, lineterminator="\r\n").writerow(
                        export_headers(scope)
                    )
                async for batch in iter_admin_log_export(
                    scope, row_limit=row_limit, global_id=global_id
                ):
                    safe_batch = [
                        [_csv_safe(value) for value in row]
                        for row in batch
                    ]
                    with path.open(
                        "a", encoding="utf-8", newline=""
                    ) as handle:
                        csv.writer(
                            handle, lineterminator="\r\n"
                        ).writerows(safe_batch)
                return path
        except BaseException:
            if path is not None:
                await asyncio.to_thread(path.unlink, missing_ok=True)
            raise


def _create_admin_xlsx(scope: AdminLogExportScope) -> tuple[Any, Any]:
    try:
        from openpyxl import Workbook
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("ADMIN_LOG_XLSX_UNAVAILABLE") from exc
    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet(
        "Bank" if scope == "bank" else "Panels"
    )
    sheet.append(export_headers(scope))
    return workbook, sheet


async def _build_admin_xlsx(
    scope: AdminLogExportScope,
    *,
    row_limit: int | None,
    global_id: int | None = None,
) -> Path:
    path: Path | None = None
    async with _ADMIN_EXPORT_CONCURRENCY:
        try:
            async with asyncio.timeout(_ADMIN_EXPORT_TIMEOUT_SEC):
                path = await asyncio.to_thread(
                    _make_export_path, ".xlsx"
                )
                workbook, sheet = await asyncio.to_thread(
                    _create_admin_xlsx, scope
                )
                async for batch in iter_admin_log_export(
                    scope, row_limit=row_limit, global_id=global_id
                ):
                    for row in batch:
                        sheet.append(
                            [_csv_safe(value) for value in row]
                        )
                await asyncio.to_thread(workbook.save, path)
                return path
        except BaseException:
            if path is not None:
                await asyncio.to_thread(path.unlink, missing_ok=True)
            raise


@router.get(
    "/export.csv",
    summary="CSV export журнала Банка или Панелей",
)
async def admin_logs_export_csv(
    scope: Annotated[Literal["bank", "panels"], Query()],
    rows: Annotated[AdminLogExportRows, Query()] = "100000",
    global_id: Annotated[ApiExternalGlobalId | None, Query()] = None,
    *,
    ctx: Annotated[Any, Depends(require_admin)],
) -> FileResponse:
    try:
        path = await _build_admin_csv(
            scope,
            row_limit=_export_row_limit(rows),
            global_id=int(global_id) if global_id is not None else None,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ADMIN_LOG_EXPORT_UNAVAILABLE",
        ) from exc
    day = datetime.now(UTC).date().isoformat()
    return await _admin_plain_file_response(
        path,
        f"EFHC_{scope}_global_{global_id}_{day}.csv"
        if global_id is not None
        else f"EFHC_{scope}_log_{day}.csv",
        "text/csv; charset=utf-8",
    )


@router.get(
    "/export.xlsx",
    summary="XLSX export журнала Банка или Панелей",
)
async def admin_logs_export_xlsx(
    scope: Annotated[Literal["bank", "panels"], Query()],
    rows: Annotated[AdminLogExportRows, Query()] = "100000",
    global_id: Annotated[ApiExternalGlobalId | None, Query()] = None,
    *,
    ctx: Annotated[Any, Depends(require_admin)],
) -> FileResponse:
    try:
        path = await _build_admin_xlsx(
            scope,
            row_limit=_export_row_limit(rows),
            global_id=int(global_id) if global_id is not None else None,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ADMIN_LOG_EXPORT_UNAVAILABLE",
        ) from exc
    day = datetime.now(UTC).date().isoformat()
    return await _admin_plain_file_response(
        path,
        f"EFHC_{scope}_global_{global_id}_{day}.xlsx"
        if global_id is not None
        else f"EFHC_{scope}_log_{day}.xlsx",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


async def _admin_plain_file_response(
    path: Path, filename: str, media_type: str
) -> FileResponse:
    try:
        file = await prepare_delivery_file(path, filename, media_type)
    except ExportTooLarge as exc:
        path.unlink(missing_ok=True)
        raise HTTPException(
            status_code=413, detail="JOURNAL_EXPORT_TOO_LARGE"
        ) from exc
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return FileResponse(
        path=file.path,
        media_type=file.media_type,
        filename=file.filename,
        background=BackgroundTask(_delete_export, str(file.path)),
    )


@router.post(
    "/export-ticket",
    summary="Prepare one protected Admin journal download",
)
async def admin_logs_export_ticket(
    body: AdminNativeExportRequest,
    delivery: Annotated[
        Literal["browser", "telegram"],
        Query(),
    ] = "browser",
    *,
    ctx: Annotated[Any, Depends(require_admin)],
) -> JSONResponse:
    path: Path | None = None
    chat_id: int | None = None
    if body.scope != "reports" and (
        body.source != "all"
        or body.severity != "all"
        or body.time != "latest"
    ):
        raise HTTPException(
            status_code=422, detail="ADMIN_LOG_EXPORT_FILTER_INVALID"
        )
    if delivery == "telegram":
        try:
            chat_id = await verified_export_recipient(ctx.global_id)
        except ExportRecipientUnavailable as exc:
            raise HTTPException(
                status_code=409,
                detail="JOURNAL_EXPORT_TELEGRAM_REQUIRED",
            ) from exc
    headers = {
        "Cache-Control": "private, no-store",
        "Referrer-Policy": "no-referrer",
    }
    try:
        path, filename, media_type = await build_native_admin_export(
            body
        )
        file = await prepare_delivery_file(path, filename, media_type)
        path = file.path
        if delivery == "telegram":
            if chat_id is None:
                raise ExportRecipientUnavailable(
                    "JOURNAL_EXPORT_TELEGRAM_REQUIRED"
                )
            await send_export_document(ctx.global_id, chat_id, file)
            path.unlink(missing_ok=True)
            return JSONResponse(
                {"delivery": "telegram", "filename": file.filename},
                headers=headers,
            )
        ticket = DOWNLOADS.issue(path, file.filename, file.media_type)
        return JSONResponse(
            {"ticket": ticket, "filename": file.filename},
            headers=headers,
        )
    except MonthlyEconomyUnavailable as exc:
        if path is not None:
            path.unlink(missing_ok=True)
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ExportTooLarge as exc:
        if path is not None:
            path.unlink(missing_ok=True)
        raise HTTPException(
            status_code=413, detail="JOURNAL_EXPORT_TOO_LARGE"
        ) from exc
    except (ExportRecipientUnavailable, ExportDeliveryRejected) as exc:
        if path is not None:
            path.unlink(missing_ok=True)
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ExportDeliveryUncertain as exc:
        if path is not None:
            path.unlink(missing_ok=True)
        raise HTTPException(
            status_code=503, detail="JOURNAL_EXPORT_TELEGRAM_UNCERTAIN"
        ) from exc
    except ExportCapacityError as exc:
        if path is not None:
            path.unlink(missing_ok=True)
        raise HTTPException(
            status_code=503, detail="ADMIN_LOG_EXPORT_CAPACITY"
        ) from exc
    except asyncio.CancelledError:
        if path is not None:
            path.unlink(missing_ok=True)
        raise
    except Exception as exc:
        if path is not None:
            path.unlink(missing_ok=True)
        raise HTTPException(
            status_code=503, detail="ADMIN_LOG_EXPORT_UNAVAILABLE"
        ) from exc


@router.get(
    "/export-download",
    summary="Redeem a prepared Admin journal capability",
)
@router.head("/export-download", include_in_schema=False)
async def admin_logs_export_download(
    request: Request,
    download_token: Annotated[str, Query(min_length=43, max_length=43)],
) -> Response:
    # This opaque short-lived capability authorizes only one
    # already-built
    # immutable file. It cannot create an export, change filters or read
    # data.
    grant = (
        DOWNLOADS.lookup(download_token)
        if request.method == "HEAD"
        else DOWNLOADS.redeem(download_token)
    )
    if grant is None:
        raise HTTPException(
            status_code=404,
            detail="ADMIN_LOG_DOWNLOAD_UNAVAILABLE",
            headers={"Cache-Control": "private, no-store"},
        )
    headers = {
        "Content-Disposition": (
            'attachment; filename="'
            f"""{grant.filename}"""
            '"'
        ),
        "Content-Length": str(grant.size),
        "Content-Type": grant.media_type,
        "Cache-Control": "private, no-store",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
        "Access-Control-Allow-Origin": "https://web.telegram.org",
        "Accept-Ranges": "none",
    }
    if request.method == "HEAD":
        return Response(headers=headers)
    try:
        handle = grant.path.open("rb")
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail="ADMIN_LOG_DOWNLOAD_UNAVAILABLE",
            headers={"Cache-Control": "private, no-store"},
        ) from exc

    async def stream() -> AsyncIterator[bytes]:
        try:
            while chunk := await asyncio.to_thread(handle.read, 65536):
                yield chunk
        finally:
            handle.close()

    return StreamingResponse(
        stream(),
        headers=headers,
        background=BackgroundTask(handle.close),
    )
