"""Optional receipt storage must preserve the caller transaction."""
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services import bot_account_service


@pytest.mark.asyncio
async def test_receipt_uses_savepoint_and_never_commits_root(monkeypatch):
    db = MagicMock()
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    savepoint = MagicMock()
    savepoint.__aenter__ = AsyncMock(return_value=savepoint)
    savepoint.__aexit__ = AsyncMock(return_value=False)
    db.begin_nested.return_value = savepoint
    write = AsyncMock(side_effect=RuntimeError("optional receipt table absent"))
    monkeypatch.setattr(bot_account_service.telegram_update_crud, "insert_update_receipt", write)
    now = datetime.now(UTC)
    with pytest.raises(RuntimeError, match="optional receipt table absent"):
        await bot_account_service.record_update_receipt(db, update_id=123, received_at=now)
    write.assert_awaited_once_with(db, update_id=123, received_at=now)
    savepoint.__aexit__.assert_awaited_once()
    db.commit.assert_not_awaited()
    db.rollback.assert_not_awaited()
