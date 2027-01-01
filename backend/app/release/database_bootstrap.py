"""One-shot clean database migration, validation and seeding."""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from app.release.database_connection import connect
from app.release.database_validation import validate_database
from app.release.economy_monthly_schema_upgrade import ensure_daily_schema
from app.release.ton_provider_credentials_schema_upgrade import (
    ensure_ton_credentials_schema,
)
from sqlalchemy import create_engine
from app.release.initial_data import (
    initial_bank_balance,
    seed_initial_data,
    validate_initial_data,
)


def _upgrade_head() -> None:
    backend_dir = Path(__file__).resolve().parents[2]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option(
        "script_location",
        str(backend_dir / "migrations"),
    )
    command.upgrade(cfg, "head")
    # Explicit migration job only; frozen 0001 remains unchanged.
    engine = create_engine("postgresql+psycopg2://", creator=connect)
    try:
        with engine.begin() as conn:
            ensure_daily_schema(conn)
            ensure_ton_credentials_schema(conn)
    finally:
        engine.dispose()


def main() -> int:
    # Reject invalid configuration before migration.
    initial_bank_balance()
    print("EFHC database bootstrap: migration start")
    _upgrade_head()
    print(validate_database())
    print(seed_initial_data())
    print(validate_initial_data())
    print(validate_database())
    print("EFHC database bootstrap: complete")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
