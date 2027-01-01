(
    'Native Admin downloads: immutable server-built files, never '
    'client uploads.'
)

from __future__ import annotations

import asyncio
import csv
import json
import os
import re
import shutil
import tempfile
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from app.core.database_core import db_session
from app.identity.api_contract import ApiExternalGlobalId
from app.lib.ton_address import canonicalize_ton_address
from app.services.admin.admin_log_export_service import (
    ADMIN_LOG_EXPORT_BATCH_SIZE,
    export_headers,
    iter_admin_log_export,
)
from app.services.admin.admin_native_export_adapters import (
    NativeAdapter,
    prepare_other_adapter,
)
from app.services.admin.admin_transfer_log_service import list_transfers
from app.services.journal_export_delivery import (
    MAX_EXPORT_BYTES,
    ExportTooLarge,
)
from app.services.journal_export_quota import ExportClaim
from app.services.profile_history_download import (
    ProfileExportDownloadStore,
)
from pydantic import BaseModel, ConfigDict, Field, model_validator

ExportScope = Literal[
    "bank",
    "panels",
    "reports",
    "bonuses",
    "referrals",
    "withdrawals",
    "orders",
    "user_orders",
    "vip_issuance",
    "deposits",
    "vip_map",
    "economy_monthly",
]
ExportFormat = Literal["json", "csv", "txt", "xlsx"]
ExportRows = Literal["100", "1000", "100000", "1000000", "all"]
ReportSource = Literal[
    "all",
    "task",
    "bank",
    "withdraw",
    "deposit",
    "referral",
    "ads",
    "panel",
    "exchange",
    "shop",
    "admin_manual",
]
ReportSeverity = Literal["all", "attention", "success", "info"]
ReportTime = Literal["latest", "hour", "day", "month", "year"]


class AdminNativeExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: ExportScope
    format: ExportFormat
    rows: ExportRows = "100000"
    global_id: ApiExternalGlobalId | None = None
    month_start: str | None = Field(
        default=None, pattern=r"^[0-9]{4}-[0-9]{2}-01$"
    )
    year: int | None = Field(default=None, ge=2026, le=2029)
    source: ReportSource = "all"
    severity: ReportSeverity = "all"
    time: ReportTime = "latest"
    bonus_source: Literal["all", "tasks", "referrals", "manual"] = "all"
    bonus_period: Literal[
        "all", "24h", "7d", "30d", "90d", "custom"
    ] = "all"
    date_from: datetime | None = None
    date_to: datetime | None = None
    vip_status: Literal["all", "waiting", "issued", "rejected"] = "all"
    wallet_search: str | None = Field(default=None, max_length=80)
    map_state: Literal[
        "all", "available", "unavailable", "occupied", "not-listed"
    ] = "all"
    map_search: str = Field(
        default="", max_length=4, pattern=r"^[0-9]*$"
    )

    @model_validator(mode="after")
    def check_scope(self) -> AdminNativeExportRequest:
        if self.scope == "economy_monthly":
            if ((self.month_start is None) == (self.year is None)
                    or self.global_id is not None
                    or self.format != "xlsx" or self.rows != "all"):
                raise ValueError("ADMIN_LOG_EXPORT_FILTER_INVALID")
            if self.month_start is not None:
                date.fromisoformat(self.month_start)
        elif self.month_start is not None or self.year is not None:
            raise ValueError("ADMIN_LOG_EXPORT_FILTER_INVALID")
        if (
            self.scope
            in {"reports", "bonuses", "referrals", "user_orders"}
            and self.global_id is None
        ):
            raise ValueError("ADMIN_LOG_EXPORT_GLOBAL_ID_REQUIRED")
        if self.scope == "orders" and self.global_id is not None:
            raise ValueError("ADMIN_LOG_EXPORT_FULL_SCOPE_REQUIRED")
        if (
            self.scope
            in {
                "bonuses",
                "referrals",
                "withdrawals",
                "user_orders",
                "vip_issuance",
                "vip_map",
            }
            and self.rows != "all"
        ):
            raise ValueError("ADMIN_LOG_EXPORT_FULL_SCOPE_REQUIRED")
        if (
            self.scope
            in {"bonuses", "orders", "user_orders", "vip_map"}
            and self.format == "txt"
        ):
            raise ValueError("ADMIN_LOG_EXPORT_FORMAT_INVALID")
        if self.scope != "reports" and (
            self.source != "all"
            or self.severity != "all"
            or self.time != "latest"
        ):
            raise ValueError("ADMIN_LOG_EXPORT_FILTER_INVALID")
        if self.scope != "bonuses" and (
            self.bonus_source != "all"
            or self.bonus_period != "all"
            or self.date_from is not None
            or self.date_to is not None
        ):
            raise ValueError("ADMIN_LOG_EXPORT_FILTER_INVALID")
        if (
            self.scope == "bonuses"
            and self.bonus_period in {"24h", "7d", "30d", "90d"}
            and self.date_from is None
        ):
            raise ValueError("ADMIN_LOG_EXPORT_DATE_INVALID")
        if self.date_from is not None and self.date_from.tzinfo is None:
            raise ValueError("ADMIN_LOG_EXPORT_DATE_INVALID")
        if self.date_to is not None and self.date_to.tzinfo is None:
            raise ValueError("ADMIN_LOG_EXPORT_DATE_INVALID")
        if (
            self.date_from is not None
            and self.date_to is not None
            and self.date_from > self.date_to
        ):
            raise ValueError("ADMIN_LOG_EXPORT_DATE_INVALID")
        if self.vip_status != "all" and (
            self.scope != "vip_issuance" or self.global_id is None
        ):
            raise ValueError("ADMIN_LOG_EXPORT_FILTER_INVALID")
        if self.scope != "deposits" and self.wallet_search is not None:
            raise ValueError("ADMIN_LOG_EXPORT_FILTER_INVALID")
        if self.wallet_search is not None:
            canonicalize_ton_address(self.wallet_search)
        if self.scope != "vip_map" and (
            self.map_state != "all" or self.map_search
        ):
            raise ValueError("ADMIN_LOG_EXPORT_FILTER_INVALID")
        return self


class ExportCapacityError(RuntimeError):
    (
        'The complete requested export cannot safely fit in ephemeral '
        'storage.'
    )


# The limit is actual local filesystem capacity, not a row or user file
# cap.
# Keep room for the application and concurrent work. No partial file is
# issued.
_DISK_RESERVE = 64 * 1024 * 1024
_BUILD_GATE = asyncio.Semaphore(1)
_BUILD_TIMEOUT = 900
_DOWNLOAD_TTL = 120


class _AdminDownloadStore(ProfileExportDownloadStore):
    def issue(
        self,
        path: Path,
        filename: str,
        media_type: str,
        *,
        claim: ExportClaim | None = None,
    ) -> str:
        try:
            return super().issue(
                path, filename, media_type, claim=claim
            )
        except ValueError as exc:
            raise ExportCapacityError(
                "ADMIN_LOG_EXPORT_CAPACITY"
            ) from exc


DOWNLOADS = _AdminDownloadStore(
    ttl=_DOWNLOAD_TTL,
    max_entries=4,
    max_bytes=shutil.disk_usage(tempfile.gettempdir()).total,
    max_requests=3,
)
MEDIA_TYPES: dict[str, str] = {
    "csv": "text/csv; charset=utf-8",
    "json": "application/json; charset=utf-8",
    "txt": "text/plain; charset=utf-8",
    "xlsx": (
        'application/vnd.openxmlformats-officedocument.spreadsheetml.sh'
        'eet'
    ),
}

_REPORT_HEADERS = [
    "event_id",
    "title",
    "summary",
    "severity",
    "source",
    "amount_d8",
    "balance",
    "direction",
    "created_at",
    "redacted_fields",
]
_SOURCE_RULES = (
    ("task", ("task",)),
    ("withdraw", ("withdraw",)),
    ("deposit", ("deposit", "ton")),
    ("bank", ("bank", "mint", "burn")),
    ("referral", ("referral", "refer")),
    ("ads", ("advert", "rewarded_ad", "ad_bonus")),
    ("panel", ("panel",)),
    ("exchange", ("exchange", "convert")),
    ("shop", ("shop", "purchase", "nft", "vip")),
    ("admin_manual", ("admin", "manual")),
)
_TITLES = {
    "task": "Task bonus event",
    "withdraw": "Withdrawal money-path event",
    "deposit": "Deposit ledger event",
    "bank": "Bank ledger event",
    "referral": "Referral ledger event",
    "ads": "Advertising ledger event",
    "panel": "Panel ledger event",
    "exchange": "Exchange ledger event",
    "shop": "Shop ledger event",
    "admin_manual": "Manual Admin ledger event",
    "all": "Ledger event",
}
_SOURCE_LABELS = {
    "all": "Все источники",
    "task": "Задачи",
    "bank": "Банк",
    "withdraw": "Выводы",
    "deposit": "Депозиты",
    "referral": "Рефералы",
    "ads": "Реклама",
    "panel": "Панели",
    "exchange": "Обмен",
    "shop": "Магазин",
    "admin_manual": "Ручные Admin-операции",
}
_SEVERITY_LABELS = {
    "all": "Все статусы",
    "attention": "Внимание",
    "success": "Успешные",
    "info": "Инфо",
}
_TIME_LABELS = {
    "latest": "Последние",
    "hour": "За час",
    "day": "За сутки",
    "month": "За месяц",
    "year": "За год",
}
_TIME_DELTAS = {
    "hour": timedelta(hours=1),
    "day": timedelta(days=1),
    "month": timedelta(days=30),
    "year": timedelta(days=365),
}
_BALANCE_LABELS = {
    "main": "основной баланс",
    "bonus": "бонусный баланс",
    "bank": "банк",
}
_DIRECTION_LABELS = {
    "user_credit": "зачисление пользователю",
    "user_debit": "списание пользователя",
    "bank_credit": "зачисление банку",
    "bank_debit": "списание банка",
}
_SENSITIVE_REASON = re.compile(
    r"(?i)\b(token|authorization|secret|password|signature|private_key|idempotency_key|init_data)"
    r"\s*[:=]\s*[^\s,;]+"
)


def _ensure_space(anticipated: int = 0) -> None:
    if (
        shutil.disk_usage(tempfile.gettempdir()).free
        < _DISK_RESERVE + anticipated
    ):
        raise ExportCapacityError("ADMIN_LOG_EXPORT_CAPACITY")


class _SpaceBudget:
    (
        'Check free storage at least once per MiB instead of one stat '
        'per row.'
    )

    def __init__(self) -> None:
        self.remaining = 0

    def consume(self, anticipated: int) -> None:
        if anticipated > self.remaining:
            _ensure_space(max(anticipated, 1024 * 1024))
            self.remaining = max(anticipated, 1024 * 1024)
        self.remaining -= anticipated


def _sweep_stale_native_files(now: datetime) -> None:
    cutoff = now.timestamp() - _BUILD_TIMEOUT - _DOWNLOAD_TTL - 60
    for path in Path(tempfile.gettempdir()).glob("efhc_admin_native_*"):
        try:
            if (
                not path.is_symlink()
                and path.is_file()
                and path.stat().st_mtime < cutoff
            ):
                path.unlink(missing_ok=True)
        except OSError:
            continue


def _path(suffix: str) -> Path:
    _ensure_space()
    fd, name = tempfile.mkstemp(
        prefix="efhc_admin_native_", suffix=suffix
    )
    os.close(fd)
    return Path(name)


def _safe_cell(value: object) -> str:
    raw = (
        ("true" if value else "false")
        if isinstance(value, bool)
        else str(value if value is not None else "")
    )
    return "'" + raw if raw.startswith(("=", "+", "-", "@")) else raw


def _reason_text(value: str) -> str:
    return (
        _SENSITIVE_REASON.sub(
            lambda m: m.group(1) + "=[REDACTED]", value.strip()
        )
        or "—"
    )


def _report_row(
    item: Any, request: AdminNativeExportRequest, now: datetime
) -> list[Any] | None:
    raw = str(item.reason)
    lowered = raw.lower()
    source = next(
        (
            key
            for key, words in _SOURCE_RULES
            if any(word in lowered for word in words)
        ),
        "all",
    )
    severity = (
        "attention"
        if "reject" in lowered
        or "fail" in lowered
        or item.direction == "user_debit"
        else "success"
        if item.direction == "user_credit"
        else "info"
    )
    if request.source != "all" and request.source != source:
        return None
    if request.severity != "all" and request.severity != severity:
        return None
    created = str(item.created_at).strip() or "—"
    delta = _TIME_DELTAS.get(request.time)
    if delta is not None:
        try:
            observed = datetime.fromisoformat(
                created.replace("Z", "+00:00")
            )
            if observed.tzinfo is None:
                observed = observed.replace(tzinfo=UTC)
        except ValueError:
            observed = None
        if observed is not None and now - observed > delta:
            return None
    summary = _reason_text(raw)
    return [
        str(item.id),
        _TITLES[source],
        summary,
        severity,
        source,
        str(item.amount),
        _BALANCE_LABELS.get(item.balance_type, "тип баланса скрыт"),
        _DIRECTION_LABELS.get(item.direction, "операция"),
        created,
        sum(
            marker in summary
            for marker in ("[REDACTED]", "•••", "<redacted>")
        ),
    ]


async def _report_rows(
    request: AdminNativeExportRequest, now: datetime
) -> AsyncIterator[list[Any]]:
    before: tuple[datetime, int] | None = None
    remaining = None if request.rows == "all" else int(request.rows)
    delta = _TIME_DELTAS.get(request.time)
    # The same inclusive UTC cutoff used by _report_row is indexed in
    # SQL.
    since = now - delta if delta is not None else None
    while remaining is None or remaining > 0:
        async with db_session() as db:
            page = await list_transfers(
                db,
                global_id=request.global_id,
                reason="",
                limit=ADMIN_LOG_EXPORT_BATCH_SIZE,
                before=before,
                since=since,
            )
        if not page.ok:
            raise RuntimeError("ADMIN_LOG_EXPORT_INVALID_PAGE")
        if not page.items:
            break
        for item in page.items:
            if (
                request.global_id is not None
                and item.global_id != request.global_id
            ):
                raise RuntimeError("ADMIN_LOG_EXPORT_SCOPE_VIOLATION")
            row = _report_row(item, request, now)
            if row is not None:
                yield row
                if remaining is not None:
                    remaining -= 1
                    if remaining == 0:
                        return
        if not page.next_cursor:
            break
        last = page.items[-1]
        cursor = (
            datetime.fromisoformat(
                last.created_at.replace("Z", "+00:00")
            ),
            int(last.id),
        )
        if before is not None and cursor >= before:
            raise RuntimeError("ADMIN_LOG_EXPORT_CURSOR_LOOP")
        before = cursor


async def _ledger_rows(
    request: AdminNativeExportRequest,
) -> AsyncIterator[list[Any]]:
    assert request.scope in ("bank", "panels")
    row_limit = None if request.rows == "all" else int(request.rows)
    selected = (
        int(request.global_id)
        if request.global_id is not None
        else None
    )
    async for batch in iter_admin_log_export(
        request.scope, row_limit=row_limit, global_id=selected
    ):
        for row in batch:
            if (
                request.global_id is not None
                and row[2] != request.global_id
            ):
                raise RuntimeError("ADMIN_LOG_EXPORT_SCOPE_VIOLATION")
            yield [_safe_cell(value) for value in row]


async def _read_report_spool(path: Path) -> AsyncIterator[list[Any]]:
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            yield json.loads(line)


async def _spool_report(
    request: AdminNativeExportRequest, now: datetime, path: Path
) -> int:
    count = 0
    budget = _SpaceBudget()
    with path.open("w", encoding="utf-8") as handle:
        async for row in _report_rows(request, now):
            line = json.dumps(row, ensure_ascii=False) + "\n"
            budget.consume(len(line.encode("utf-8")))
            handle.write(line)
            count += 1
    return count


def _filters(request: AdminNativeExportRequest) -> dict[str, str]:
    return {
        "source": _SOURCE_LABELS[request.source],
        "severity": _SEVERITY_LABELS[request.severity],
        "time": _TIME_LABELS[request.time],
    }


def _metadata(
    request: AdminNativeExportRequest, now: datetime, count: int
) -> dict[str, Any]:
    generated = now.isoformat()
    if request.scope == "reports":
        return {
            "kind": "efhc_admin_safe_logs",
            "generated_at": generated,
            "count": count,
            "filters": _filters(request),
            "safety": (
                'sanitized transfer-log snapshot; raw payload, secrets '
                'and idempotency data excluded'
            ),
        }
    return {
        "kind": "efhc_admin_log_export",
        "generated_at": generated,
        "scope": request.scope,
        "rows": request.rows,
        "global_id": request.global_id,
        "source_format": "server_csv",
    }


async def _write_text(
    path: Path,
    request: AdminNativeExportRequest,
    headers: list[str],
    rows: AsyncIterator[list[Any]],
    now: datetime,
    count: int,
    adapter: NativeAdapter | None = None,
) -> None:
    budget = _SpaceBudget()
    csv_bom = (
        adapter.csv_bom
        if adapter is not None
        else request.scope != "reports"
    )
    with path.open(
        "w",
        encoding="utf-8-sig"
        if request.format == "csv" and csv_bom
        else "utf-8",
        newline="",
    ) as handle:
        row_count = 0

        def check_size_periodically() -> None:
            nonlocal row_count
            row_count += 1
            if row_count % 1024 == 0:
                handle.flush()
                if path.stat().st_size > MAX_EXPORT_BYTES:
                    raise ExportTooLarge("JOURNAL_EXPORT_TOO_LARGE")

        if request.format == "json":
            metadata = json.dumps(
                adapter.metadata
                if adapter is not None
                else _metadata(request, now, count),
                ensure_ascii=False,
            )
            handle.write(metadata[:-1] + ', "items": [')
            first = True
            async for row in rows:
                value = json.dumps(
                    dict(zip(headers, row, strict=False)),
                    ensure_ascii=False,
                )
                budget.consume(len(value.encode("utf-8")) + 2)
                handle.write(("" if first else ",\n") + value)
                first = False
                check_size_periodically()
            handle.write("]}\n")
        elif request.format == "csv":
            writer = csv.writer(
                handle,
                lineterminator="\r\n",
                delimiter=adapter.csv_delimiter
                if adapter is not None
                else ",",
                quoting=csv.QUOTE_ALL
                if adapter is not None and adapter.csv_quote_all
                else csv.QUOTE_MINIMAL,
            )
            writer.writerow(headers)
            async for row in rows:
                budget.consume(
                    sum(
                        len(str(value).encode("utf-8")) * 2 + 4
                        for value in row
                    )
                )
                writer.writerow(
                    [_safe_cell(value) for value in row]
                    if adapter is not None or request.scope == "reports"
                    else row
                )
                check_size_periodically()
        elif request.scope == "reports":
            labels = _filters(request)
            handle.write(
                
                    'EFHC Admin — безопасная выгрузка журнала для '
                    'анализа\n'
                    'Сформировано: '
                    f"""{now.isoformat()}"""
                    '\n'
                    'Событий: '
                    f"""{count}"""
                    '\n'
                    'Фильтры: источник='
                    f"""{labels['source']}"""
                    '; статус='
                    f"""{labels['severity']}"""
                    '; период='
                    f"""{labels['time']}"""
                    '\n'
                    'Raw payload, secrets, idempotency data: excluded\n'
                    '\n'
                
            )
            async for row in rows:
                text = (
                    
                        '#'
                        f"""{row[0]}"""
                        ' · '
                        f"""{row[1]}"""
                        ' · '
                        f"""{row[3]}"""
                        '\n'
                        f"""{row[5]}"""
                        ' EFHC · '
                        f"""{row[7]}"""
                        ' · '
                        f"""{row[6]}"""
                        '\n'
                        f"""{row[4]}"""
                        ' · '
                        f"""{row[8]}"""
                        '\n'
                        f"""{row[2]}"""
                        '\n'
                        'Скрыто полей: '
                        f"""{row[9]}"""
                        '\n'
                        '\n'
                    
                )
                budget.consume(len(text.encode("utf-8")))
                handle.write(text)
                check_size_periodically()
        else:
            handle.write("\t".join(headers) + "\n")
            async for row in rows:
                line = (
                    "\t".join(
                        ("true" if value else "false")
                        if isinstance(value, bool)
                        else str(value)
                        for value in row
                    )
                    + "\n"
                )
                budget.consume(len(line.encode("utf-8")))
                handle.write(line)
                check_size_periodically()


async def _write_xlsx(
    path: Path,
    request: AdminNativeExportRequest,
    headers: list[str],
    rows: AsyncIterator[list[Any]],
    now: datetime,
    count: int,
    adapter: NativeAdapter | None = None,
) -> None:
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell

    workbook = Workbook(write_only=True)
    sheet_base = (
        adapter.sheet
        if adapter is not None
        else {
            "bank": "Bank",
            "panels": "Panels",
            "reports": "Admin logs",
        }[request.scope]
    )
    sheet = workbook.create_sheet(sheet_base)
    row_count = 0
    budget = _SpaceBudget()
    try:
        if request.scope == "reports":
            labels = _filters(request)
            metadata = [
                [
                    (
                        'EFHC Admin — безопасная выгрузка журнала для '
                        'анализа'
                    )
                ],
                ["Сформировано", now.isoformat()],
                ["Событий", count],
                ["Фильтр: источник", labels["source"]],
                ["Фильтр: статус", labels["severity"]],
                ["Фильтр: период", labels["time"]],
                [
                    "Safety",
                    "Raw payload, secrets, idempotency data: excluded",
                ],
                [],
            ]
            for row in metadata:
                sheet.append(row)
            row_count += len(metadata)
        sheet.append(headers)
        row_count += 1
        async for row in rows:
            budget.consume(
                sum(
                    len(str(value).encode("utf-8")) * 6 + 128
                    for value in row
                )
            )
            if row_count >= 1_048_576:
                sheet.close()
                sheet = workbook.create_sheet(
                    f"{sheet_base} {len(workbook.worksheets) + 1}"
                )
                sheet.append(headers)
                row_count = 1
            if request.scope == "economy_monthly":
                # The dedicated aggregate adapter only emits text.
                # Never let Excel round decimal strings or execute
                # formulas, including values starting with a minus.
                cells = []
                for value in row:
                    cell = WriteOnlyCell(sheet, value=str(value))
                    cell.data_type = "s"
                    cells.append(cell)
                sheet.append(cells)
            else:
                sheet.append(
                    [
                        _safe_cell(value)
                        if isinstance(value, str)
                        else value
                        for value in row
                    ]
                    if adapter is not None or request.scope == "reports"
                    else row
                )
            row_count += 1
        sheet.close()
        # The compressed archive is bounded by its existing XML sheet
        # spools
        # plus a small packaging reserve. Check before writing the final
        # ZIP.
        uncompressed_bytes = 0
        for current in workbook.worksheets:
            writer = getattr(current, "_writer", None)
            if writer is not None:
                uncompressed_bytes += Path(writer.out).stat().st_size
        _ensure_space(uncompressed_bytes + 64 * 1024)
        # The XLSX library writes the ZIP in a thread. Do not unlink its
        # file
        # or sheet spools while that thread still owns them if
        # timeout/cancel fires.
        saving = asyncio.create_task(
            asyncio.to_thread(workbook.save, path)
        )
        try:
            await asyncio.shield(saving)
        except asyncio.CancelledError:
            await saving
            raise
        _ensure_space()
    finally:
        # openpyxl write-only worksheets spool temporary XML before
        # save. On a
        # failed/cancelled export, close and remove only this workbook's
        # spools.
        for current in workbook.worksheets:
            try:
                if not current.closed:
                    current.close()
                writer = getattr(current, "_writer", None)
                if writer is not None and Path(writer.out).exists():
                    writer.cleanup()
            except (
                OSError,
                ValueError,
                RuntimeError,
                TypeError,
                AttributeError,
            ):
                pass
        workbook.close()


def filename_for(
    request: AdminNativeExportRequest, now: datetime
) -> str:
    day = now.date().isoformat()
    if request.scope == "reports":
        scope = (
            f"-global-{request.global_id}"
            if request.global_id is not None
            else ""
        )
        return f"efhc-admin-safe-logs{scope}-{day}.{request.format}"
    if request.global_id is not None:
        return (
            'EFHC_'
            f"""{request.scope}"""
            '_global_'
            f"""{request.global_id}"""
            '_'
            f"""{day}"""
            '.'
            f"""{request.format}"""
        )
    return f"EFHC_{request.scope}_log_{day}.{request.format}"


async def build_native_admin_export(
    request: AdminNativeExportRequest,
) -> tuple[Path, str, str]:
    now = datetime.now(UTC)
    path: Path | None = None
    report_spool: Path | None = None
    async with _BUILD_GATE:
        try:
            async with asyncio.timeout(_BUILD_TIMEOUT):
                _sweep_stale_native_files(now)
                path = _path("." + request.format)
                count = 0
                adapter: NativeAdapter | None = None
                if request.scope == "reports":
                    report_spool = _path(".jsonl")
                    count = await _spool_report(
                        request, now, report_spool
                    )
                    headers = _REPORT_HEADERS
                    rows = _read_report_spool(report_spool)
                elif request.scope in {"bank", "panels"}:
                    headers = export_headers(request.scope)
                    rows = _ledger_rows(request)
                else:
                    adapter = prepare_other_adapter(request, now)
                    headers, rows = adapter.headers, adapter.rows
                if request.format == "xlsx":
                    await _write_xlsx(
                        path,
                        request,
                        headers,
                        rows,
                        now,
                        count,
                        adapter,
                    )
                else:
                    await _write_text(
                        path,
                        request,
                        headers,
                        rows,
                        now,
                        count,
                        adapter,
                    )
                _ensure_space()
                filename = (
                    adapter.filename
                    if adapter is not None
                    else filename_for(request, now)
                )
                return path, filename, MEDIA_TYPES[request.format]
        except BaseException:
            if path is not None:
                path.unlink(missing_ok=True)
            raise
        finally:
            if report_spool is not None:
                report_spool.unlink(missing_ok=True)
