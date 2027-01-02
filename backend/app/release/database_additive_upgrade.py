"""Guarded signed-release additive 0001 evolution; never runtime DDL."""

from __future__ import annotations

import argparse
import os

import sqlalchemy as sa
from sqlalchemy.engine import Connection
from cryptography.fernet import Fernet

from app.domain.ton_provider_schedule import Provider
from app.domain.ton_provider_credentials_crypto import (
    TonCredentialError, decrypt_with_cipher,
)
from app.release.database_connection import connect
from app.release.database_contract import (
    ALEMBIC_SCHEMA, ALEMBIC_TABLE, EXPECTED_SCHEMAS, expected_tables,
)
from app.release.economy_monthly_schema_upgrade import (
    ensure_monthly_schema, ensure_daily_schema,
)
from app.release.ton_provider_credentials_schema_upgrade import (
    ensure_ton_credentials_schema,
)
from app.release.ton_verification_jobs_schema_upgrade import (
    ensure_ton_verification_jobs_schema,
)

_ALLOWED = frozenset({
    ("efhc_core", "economy_monthly_snapshot"),
    ("efhc_core", "economy_daily_snapshot"),
    ("efhc_core", "ton_provider_credentials"),
    ("efhc_core", "ton_verification_jobs"),
})
_CREDENTIAL = ("efhc_core", "ton_provider_credentials")
_LOCK = 386924107651


def inventory(conn: Connection) -> frozenset[tuple[str, str]]:
    if conn.dialect.name != "postgresql" or not conn.in_transaction():
        raise RuntimeError("RELEASE_ADDITIVE_TRANSACTION_REQUIRED")
    inspector = sa.inspect(conn)
    if not EXPECTED_SCHEMAS <= set(inspector.get_schema_names()):
        raise RuntimeError("RELEASE_ADDITIVE_SCHEMA_MISSING")
    actual = frozenset(
        (schema, table) for schema in EXPECTED_SCHEMAS
        for table in inspector.get_table_names(schema=schema)
    )
    if (ALEMBIC_SCHEMA, ALEMBIC_TABLE) not in actual:
        raise RuntimeError("RELEASE_ADDITIVE_0001_REQUIRED")
    revisions = conn.execute(sa.text(
        "SELECT version_num FROM efhc_core.alembic_version"
    )).scalars().all()
    if revisions != ["0001"]:
        raise RuntimeError("RELEASE_ADDITIVE_0001_REQUIRED")
    actual -= {(ALEMBIC_SCHEMA, ALEMBIC_TABLE)}
    expected = expected_tables()
    if actual - expected or (expected - actual) - _ALLOWED:
        raise RuntimeError("RELEASE_ADDITIVE_TABLE_CONTRACT_INVALID")
    return actual


def verify_credential_master(conn: Connection) -> None:
    rows = conn.execute(sa.text(
        "SELECT provider, encrypted_api_key "
        "FROM efhc_core.ton_provider_credentials"
    )).all()
    if not rows:
        return
    master = os.environ.get("TON_PROVIDER_SECRETS_ENCRYPTION_KEY", "")
    try:
        cipher = Fernet(master.encode("ascii"))
        for name, ciphertext in rows:
            provider: Provider
            if name == "tonapi":
                provider = "tonapi"
            elif name == "toncenter":
                provider = "toncenter"
            else:
                raise ValueError
            decrypt_with_cipher(provider, ciphertext, cipher)
    except (ValueError, UnicodeError, TonCredentialError):
        raise RuntimeError(
            "RELEASE_CREDENTIAL_SOURCE_MASTER_REQUIRED"
        ) from None


def upgrade(conn: Connection) -> bool:
    """Only known additions; one transaction for all additive contracts."""
    conn.execute(sa.text(
        "SELECT pg_advisory_xact_lock(:key)"
    ), {"key": _LOCK})
    before = inventory(conn)
    if _CREDENTIAL in before:
        verify_credential_master(conn)
    changed = ensure_monthly_schema(conn)
    changed = ensure_daily_schema(conn) or changed
    changed = ensure_ton_credentials_schema(conn) or changed
    changed = ensure_ton_verification_jobs_schema(conn) or changed
    if inventory(conn) != expected_tables():
        raise RuntimeError("RELEASE_ADDITIVE_INCOMPLETE")
    verify_credential_master(conn)
    return changed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--verify-credentials", action="store_true")
    args = parser.parse_args()
    # Signed managed release only; never point at external Neon.
    if os.getenv("POSTGRES_HOST", "db") != "db":
        raise RuntimeError("RELEASE_PRIVATE_POSTGRES_REQUIRED")
    engine = sa.create_engine("postgresql+psycopg2://", creator=connect)
    try:
        with engine.begin() as conn:
            if args.apply:
                upgrade(conn)
            else:
                actual = inventory(conn)
                if args.verify_credentials and actual != expected_tables():
                    raise RuntimeError("RELEASE_ADDITIVE_INCOMPLETE")
                if _CREDENTIAL in actual:
                    verify_credential_master(conn)
    finally:
        engine.dispose()
    print("EFHC additive release contract: verified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
