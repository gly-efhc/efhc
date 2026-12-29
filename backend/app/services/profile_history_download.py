from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.services.journal_export_quota import ExportClaim


@dataclass
class ProfileExportGrant:
    path: Path
    filename: str
    media_type: str
    size: int
    expires_at: float
    timer: asyncio.TimerHandle | None = None
    requests: int = 0
    claim: ExportClaim | None = None


async def _release_expired_claim(claim: ExportClaim) -> None:
    from app.services.journal_export_quota import (
        transition_export_claim,
    )

    try:
        await transition_export_claim(claim, "pending", "rejected")
    except Exception:
        logging.getLogger(__name__).warning(
            "Journal export cleanup deferred to recovery"
        )


class ProfileExportDownloadStore:
    def __init__(
        self,
        *,
        ttl: float = 120,
        max_entries: int = 32,
        max_bytes: int = 256 * 1024 * 1024,
        max_requests: int = 3,
    ) -> None:
        if max_requests < 1:
            raise ValueError("PROFILE_EXPORT_DOWNLOAD_REQUEST_LIMIT")
        self.max_requests = max_requests
        self.ttl = ttl
        self.max_entries = max_entries
        self.max_bytes = max_bytes
        self._entries: dict[str, ProfileExportGrant] = {}

    @staticmethod
    def _key(ticket: str) -> str | None:
        if not isinstance(ticket, str) or not re.fullmatch(
            r"[A-Za-z0-9_-]{43}", ticket
        ):
            return None
        return hashlib.sha256(ticket.encode("ascii")).hexdigest()

    def _discard(self, key: str) -> None:
        entry = self._entries.pop(key, None)
        if entry is not None:
            if entry.timer is not None:
                entry.timer.cancel()
            entry.path.unlink(missing_ok=True)
            if entry.claim is not None:
                asyncio.create_task(_release_expired_claim(entry.claim))

    def issue(
        self,
        path: Path,
        filename: str,
        media_type: str,
        *,
        claim: ExportClaim | None = None,
    ) -> str:
        size = path.stat().st_size
        if (
            size <= 0
            or len(self._entries) >= self.max_entries
            or (
                sum(e.size for e in self._entries.values()) + size
                > self.max_bytes
            )
        ):
            raise ValueError("PROFILE_EXPORT_DOWNLOAD_CAPACITY")
        ticket = secrets.token_urlsafe(32)
        key = self._key(ticket)
        if key is None or key in self._entries:
            raise RuntimeError("PROFILE_EXPORT_DOWNLOAD_TOKEN")
        loop = asyncio.get_running_loop()
        entry = ProfileExportGrant(
            path,
            filename,
            media_type,
            size,
            time.monotonic() + self.ttl,
            claim=claim,
        )
        entry.timer = loop.call_later(self.ttl, self._discard, key)
        self._entries[key] = entry
        return ticket

    def lookup(self, ticket: str) -> ProfileExportGrant | None:
        key = self._key(ticket)
        if key is None:
            return None
        entry = self._entries.get(key)
        if entry is None:
            return None
        if entry.expires_at <= time.monotonic():
            self._discard(key)
            return None
        if entry.requests >= self.max_requests:
            return None
        return entry

    def redeem(self, ticket: str) -> ProfileExportGrant | None:
        entry = self.lookup(ticket)
        if entry is None:
            return None
        # Native clients may fetch once to validate and again to save
        # the file.
        # All attempts refer to the same immutable export and original
        # expiry.
        entry.requests += 1
        return entry

    def release(self, ticket: str) -> None:
        key = self._key(ticket)
        if key is not None:
            self._discard(key)
