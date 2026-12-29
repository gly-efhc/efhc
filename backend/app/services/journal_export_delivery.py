(
    'One bounded export file for ordinary browser delivery or a '
    'verified private bot chat.'
)

from __future__ import annotations

import asyncio
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
)
from aiogram.types import FSInputFile
from app.bot.bot import get_bot
from app.core.database_core import db_session
from app.identity.notification_channel import (
    NotificationChannelError,
    resolve_telegram_notification_channel,
)

MAX_EXPORT_BYTES = 50_000_000
ZIP_TEXT_BYTES = 1_000_000
_TEXT_SUFFIXES = {".csv", ".json", ".txt"}


class ExportTooLarge(ValueError):
    (
        'Reject the original document before any compression or '
        'delivery.'
    )


class ExportRecipientUnavailable(RuntimeError):
    """No verified private Telegram destination."""


class ExportDeliveryRejected(RuntimeError):
    """Telegram explicitly rejected the document."""


class ExportDeliveryUncertain(RuntimeError):
    """Telegram did not confirm whether the document was delivered."""


@dataclass(frozen=True, slots=True)
class ExportFile:
    path: Path
    filename: str
    media_type: str


def package_export_file(
    path: Path, filename: str, media_type: str
) -> ExportFile:
    (
        'Return the source or a ZIP with exactly one unchanged, safely '
        'named member.'
    )
    size = path.stat().st_size
    if size > MAX_EXPORT_BYTES:
        raise ExportTooLarge("JOURNAL_EXPORT_TOO_LARGE")
    if (
        size <= 0
        or Path(filename).name != filename
        or not filename.isascii()
    ):
        raise ValueError("JOURNAL_EXPORT_INVALID_FILE")
    if (
        size < ZIP_TEXT_BYTES
        or Path(filename).suffix not in _TEXT_SUFFIXES
    ):
        return ExportFile(path, filename, media_type)
    fd, name = tempfile.mkstemp(
        prefix="efhc_journal_export_", suffix=".zip"
    )
    os.close(fd)
    archive = Path(name)
    try:
        with ZipFile(
            archive, "w", compression=ZIP_DEFLATED, compresslevel=3
        ) as output:
            output.write(path, arcname=filename)
        if archive.stat().st_size > MAX_EXPORT_BYTES:
            raise ExportTooLarge("JOURNAL_EXPORT_TOO_LARGE")
        path.unlink()
        return ExportFile(archive, filename + ".zip", "application/zip")
    except BaseException:
        archive.unlink(missing_ok=True)
        raise


async def prepare_delivery_file(
    path: Path, filename: str, media_type: str
) -> ExportFile:
    task = asyncio.create_task(
        asyncio.to_thread(
            package_export_file, path, filename, media_type
        )
    )
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        try:
            file = await task
            file.path.unlink(missing_ok=True)
        finally:
            raise


async def verified_export_recipient(global_id: int) -> int:
    try:
        async with db_session() as db:
            channel = await resolve_telegram_notification_channel(
                db, global_id=global_id
            )
    except NotificationChannelError as exc:
        raise ExportRecipientUnavailable(
            "JOURNAL_EXPORT_TELEGRAM_REQUIRED"
        ) from exc
    if channel is None or not 0 < channel.tg_id < 2**63:
        raise ExportRecipientUnavailable(
            "JOURNAL_EXPORT_TELEGRAM_REQUIRED"
        )
    return channel.tg_id


async def send_export_document(
    global_id: int, chat_id: int, file: ExportFile
) -> int:
    # Never take the destination from a client or from the subject of an
    # Admin report.
    if await verified_export_recipient(global_id) != chat_id:
        raise ExportRecipientUnavailable(
            "JOURNAL_EXPORT_TELEGRAM_REQUIRED"
        )
    try:
        bot = get_bot()
    except Exception as exc:
        raise ExportDeliveryRejected(
            "JOURNAL_EXPORT_TELEGRAM_REJECTED"
        ) from exc
    try:
        async with asyncio.timeout(120):
            result = await bot.send_document(
                chat_id=chat_id,
                document=FSInputFile(file.path, filename=file.filename),
            )
    except (TelegramBadRequest, TelegramForbiddenError) as exc:
        raise ExportDeliveryRejected(
            "JOURNAL_EXPORT_TELEGRAM_REJECTED"
        ) from exc
    except Exception as exc:
        raise ExportDeliveryUncertain(
            "JOURNAL_EXPORT_TELEGRAM_UNCERTAIN"
        ) from exc
    if (
        result.chat.id != chat_id
        or result.chat.type != "private"
        or result.message_id <= 0
        or result.document is None
    ):
        raise ExportDeliveryUncertain(
            "JOURNAL_EXPORT_TELEGRAM_UNCERTAIN"
        )
    return result.message_id
