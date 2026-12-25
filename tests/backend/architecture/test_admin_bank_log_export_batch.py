from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

from app.services.admin import admin_log_export_service as service


def test_bank_export_uses_bounded_keyset_batches(monkeypatch):
    first = [[str(value)] for value in range(5500, 500, -1)]
    tail = [[str(value)] for value in range(500, 0, -1)]
    fetch = AsyncMock(side_effect=[first, tail])
    monkeypatch.setattr(service, "_bank_batch", fetch)

    async def collect():
        return [
            row
            async for batch in service.iter_admin_log_export(
                "bank", row_limit=100_000,
            )
            for row in batch
        ]

    rows = asyncio.run(collect())
    assert service.ADMIN_LOG_EXPORT_BATCH_SIZE == 5000
    assert len(rows) == 5500
    assert [int(row[0]) for row in rows] == list(range(5500, 0, -1))
    assert fetch.await_count == 2
    assert fetch.await_args_list[0].args == (None,)
    assert fetch.await_args_list[1].args == (501,)
    assert fetch.await_args_list[0].kwargs == {"batch_limit": 5000}
    assert fetch.await_args_list[1].kwargs == {"batch_limit": 5000}
