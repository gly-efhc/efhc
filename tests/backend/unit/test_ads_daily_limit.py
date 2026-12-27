from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from app.services.ads import ad_manager

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize(
    ("meta", "expected"),
    [
        ({"ads": {"daily_limit": 25, "primary_provider": "adsgram", "fallback_enabled": True}}, 20),
        ({"ads": {"daily_limit": 10}}, 10),
        ({"ads": {"daily_limit": 20}}, 20),
        ({"ads": {"daily_limit": 3}}, 3),
        ({"daily_limit": 25}, 20),
        ({"daily_limit": 3}, 3),
        ({"ads": {"daily_limit": 0}}, 1),
        ({"ads": {"daily_limit": "invalid"}}, 10),
        ({"ads": {}}, 10),
    ],
)
async def test_task_policy_enforces_rewarded_daily_upper_bound(
    meta: dict[str, object], expected: int, monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = SimpleNamespace(
        code="ad-task",
        active=True,
        type="watch_ad",
        total_limit=None,
        performed_count=0,
        bonus_efhc=Decimal("2.50000000"),
        meta=meta,
    )
    result = Mock()
    result.scalar_one_or_none.return_value = task
    db = SimpleNamespace()
    monkeypatch.setattr(ad_manager.crud, "read_task_policy", AsyncMock(return_value=result))

    policy = await ad_manager._load_task_policy(db, task.code)

    assert policy.daily_limit == expected
    assert policy.reward_snapshot_efhcb == Decimal("2.50000000")
    assert policy.task_code == task.code
    assert policy.fallback_enabled is False
    if policy.primary_provider:
        assert ad_manager._candidate_codes([SimpleNamespace(code="adsgram"), SimpleNamespace(code="monetag")], policy, test_mode=False) == ["adsgram"]

    counter = SimpleNamespace(successful_views=expected - 1, attempts=0)
    lock = AsyncMock(return_value=counter)
    monkeypatch.setattr(ad_manager, "_lock_daily_counter", lock)

    await ad_manager._record_attempt_and_check_limit(
        db, gid_db=2001, task_code=policy.task_code,
        daily_limit=policy.daily_limit,
    )
    assert counter.attempts == 1

    counter.successful_views = expected
    with pytest.raises(ad_manager.AdManagerError) as exc:
        await ad_manager._record_attempt_and_check_limit(
            db, gid_db=2001, task_code=policy.task_code,
            daily_limit=policy.daily_limit,
        )
    assert exc.value.code == "DAILY_LIMIT_REACHED"
    assert exc.value.status_code == 429
    assert counter.attempts == 1
    lock.assert_awaited_with(db, gid_db=2001, task_code=task.code)
