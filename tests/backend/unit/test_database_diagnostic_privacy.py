"""Engine error formatting cannot expose unnamed SQL parameters; no connection."""
from types import SimpleNamespace

import pytest
from app.core import database_core
from sqlalchemy.exc import StatementError


@pytest.mark.asyncio
async def test_engine_hides_sql_parameters_in_diagnostics(monkeypatch):
    monkeypatch.setattr(database_core, "settings", SimpleNamespace(
        database_url_asyncpg=lambda: (
            "postgresql+asyncpg://fixture:fixture@127.0.0.1/fixture"
        ),
        DB_POOL_SIZE=1, DB_MAX_OVERFLOW=0, DEBUG=False,
    ))
    engine = database_core._create_engine()
    try:
        assert engine.sync_engine.hide_parameters is True
        canary = "synthetic-private-sql-value"
        error = StatementError(
            "fixture failure", "SELECT :p", {"p": canary}, RuntimeError("fixture"),
            hide_parameters=engine.sync_engine.hide_parameters,
        )
        assert canary not in str(error)
        assert "fixture failure" in str(error) and "SELECT :p" in str(error)
    finally:
        await engine.dispose()
