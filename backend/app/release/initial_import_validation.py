"""Read-only validation and deterministic imported data digest."""

from __future__ import annotations

import hashlib
import json

from psycopg2 import sql

from app.identity.reserved_global_ids import SUPERADMIN_GLOBAL_ID_DB
from app.release.database_connection import connect
from app.release.database_contract import (
    ALEMBIC_SCHEMA,
    ALEMBIC_TABLE,
    expected_tables,
)
from app.release.database_validation import validate_database
from app.release.initial_data import validate_initial_data


def fingerprint_database() -> str:
    validate_database()
    validate_initial_data()
    result = hashlib.sha256()
    with connect() as connection:
        connection.set_session(
            isolation_level="REPEATABLE READ", readonly=True,
        )
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*) FILTER (WHERE w.global_id = %s "
                "AND w.is_active), count(*) "
                "FROM efhc_admin.admin_whitelist w "
                "JOIN efhc_admin.admin_role r ON r.admin_id = w.id "
                "WHERE lower(r.role::text) = 'superadmin'",
                (SUPERADMIN_GLOBAL_ID_DB,),
            )
            if cursor.fetchone() != (1, 1):
                raise RuntimeError(
                    "Invalid imported SuperAdmin binding"
                )
            cursor.execute(
                "SELECT set_config('TimeZone', 'UTC', true)"
            )
            cursor.execute(
                "SELECT set_config('DateStyle', 'ISO, YMD', true)"
            )
            tables = expected_tables() | {
                (ALEMBIC_SCHEMA, ALEMBIC_TABLE),
            }
            for index, (schema, table) in enumerate(sorted(tables)):
                result.update(json.dumps([schema, table]).encode())
                with connection.cursor(name=f"import_{index}") as rows:
                    rows.itersize = 1000
                    rows.execute(
                        sql.SQL(
                            "SELECT row_to_json(t)::text AS row_data "
                            "FROM {}.{} AS t ORDER BY "
                            "row_to_json(t)::text COLLATE \"C\""
                        ).format(
                            sql.Identifier(schema),
                            sql.Identifier(table),
                        )
                    )
                    for (row,) in rows:
                        data = row.encode("utf-8")
                        result.update(len(data).to_bytes(8, "big"))
                        result.update(data)
            cursor.execute(
                "SELECT n.nspname, c.relname FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE c.relkind = 'S' AND n.nspname IN "
                "('efhc_core', 'efhc_admin') ORDER BY 1, 2"
            )
            for schema, sequence in cursor.fetchall():
                cursor.execute(
                    sql.SQL(
                        "SELECT last_value, is_called FROM {}.{}"
                    ).format(
                        sql.Identifier(schema),
                        sql.Identifier(sequence),
                    )
                )
                result.update(json.dumps([
                    schema, sequence, *cursor.fetchone(),
                ]).encode())
    return result.hexdigest()


if __name__ == "__main__":
    print("EFHC_IMPORT_DIGEST=" + fingerprint_database())
