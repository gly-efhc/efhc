"""Exercise set-based scheduler persistence against the isolated PostgreSQL fixture."""
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import text
from app.crud import energy_crud


@pytest.mark.asyncio
async def test_energy_batch_exact_decimal_and_transaction(db_session):
    now = datetime(2026, 11, 28, tzinfo=UTC)
    gid = int((await db_session.execute(text(
        "INSERT INTO efhc_core.users DEFAULT VALUES RETURNING global_id"
    ))).scalar_one())
    ids = []
    for i in range(2):
        pid = (await db_session.execute(text("""
            INSERT INTO efhc_core.panels
                (global_id, public_id, activated_at, expires_at, last_generated_at, generated_kwh)
            VALUES (:gid, :public_id, :old, :expires, :old, 0)
            RETURNING id
        """), {"gid": gid, "public_id": f"PNL-{99000000+i:08d}",
               "old": now-timedelta(seconds=1), "expires": now+timedelta(seconds=1)})).scalar_one()
        ids.append(int(pid))
    await energy_crud.update_panels_generation_batch(db_session, [
        {"pid": ids[0], "new_ts": now, "add_kwh": "0.00000001"},
        {"pid": ids[1], "new_ts": now, "add_kwh": "0.12345678"},
    ])
    await energy_crud.update_users_generation_batch(db_session, [
        {"global_id": gid, "add_kwh": "0.12345679"},
    ])
    rows = (await db_session.execute(text("""
        SELECT generated_kwh, last_generated_at FROM efhc_core.panels
         WHERE global_id = :gid ORDER BY id
    """), {"gid": gid})).all()
    assert [row[0] for row in rows] == [Decimal("0.00000001"), Decimal("0.12345678")]
    assert all(row[1] == now for row in rows)
    assert (await db_session.execute(text(
        "SELECT total_generated_kwh FROM efhc_core.users WHERE global_id=:gid"
    ), {"gid": gid})).scalar_one() == Decimal("0.12345679")
    await db_session.rollback()
    assert (await db_session.execute(text(
        "SELECT count(*) FROM efhc_core.users WHERE global_id=:gid"
    ), {"gid": gid})).scalar_one() == 0
