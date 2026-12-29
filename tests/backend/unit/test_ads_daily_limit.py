from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from app.services.ads import ad_manager

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize(
    ("meta", "expected"),
    [
        ({"ads": {"daily_limit": 25, "primary_provider": "adsgram", "fallback_enabled": True}}, 25),
        ({"ads": {"daily_limit": 10}}, 10),
        ({"ads": {"daily_limit": 20}}, 20),
        ({"ads": {"daily_limit": 100}}, 100),
        ({"ads": {"daily_limit": 101}}, 100),
        ({"daily_limit": 101}, 100),
        ({"ads": {"daily_limit": 3}}, 3),
        ({"daily_limit": 25}, 25),
        ({"daily_limit": 3}, 3),
        ({"ads": {"daily_limit": 0}}, 1),
        ({"ads": {"daily_limit": "invalid"}}, 10),
        ({"ads": {}}, 10),
        ({"ads": {"daily_limit": 3, "primary_provider": "adsgram", "starts_at": "2999-01-01T00:00:00Z"}}, 3),
        ({"ads": {"daily_limit": 10, "ends_at": "2000-01-01T00:00:00Z"}}, 10),
        ({"daily_limit": 3, "starts_at": "invalid", "ends_at": "invalid"}, 3),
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
    candidates = ad_manager._candidate_codes([SimpleNamespace(code="adsgram"), SimpleNamespace(code="monetag")], policy, test_mode=False)
    assert candidates == (["adsgram"] if policy.primary_provider else [])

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


@pytest.mark.parametrize(
    ("env", "enabled", "done", "expects_reward"),
    [
        ("local", True, True, True),
        ("local", False, True, False),
        ("prod", True, True, False),
        ("local", True, False, False),
    ],
)
async def test_adsgram_genesis_test_standard_completion_is_owner_scoped_and_credits_once(
    env: str, enabled: bool, done: bool, expects_reward: bool, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ad_manager, "settings", SimpleNamespace(
        env_normalized=env, ADS_TEST_SDK_REWARD_ENABLED=enabled,
    ))
    session_id = "test-adsgram-session"
    session = SimpleNamespace(
        session_id=session_id, global_id=2001, task_code="ad-task",
        actual_provider="adsgram", primary_provider="adsgram",
        provider_public_config={}, provider_ref=session_id,
        reward_snapshot_efhcb=Decimal("0.01000000"),
        expires_at=ad_manager._now() + timedelta(minutes=10),
        shown_at=ad_manager._now(), completed_at=None, verified_at=None,
        rewarded_at=None, reward_slot_reserved_at=None, task_slot_reserved_at=None,
        status="shown", failure_code=None, fallback_count=0, test_mode=False,
        verification_level="C", estimated_revenue_usd=None, actual_revenue_usd=None,
    )
    db = SimpleNamespace(commit=AsyncMock())
    result = Mock()
    result.scalar_one_or_none.return_value = session
    monkeypatch.setattr(ad_manager.crud, "lock_session", AsyncMock(return_value=result))
    monkeypatch.setattr(ad_manager, "load_provider_config", AsyncMock(return_value=SimpleNamespace(
        verification_mode="sdk_completion_plus_session", verification_level="C",
    )))
    monkeypatch.setattr(ad_manager, "_append_event", AsyncMock())
    monkeypatch.setattr(ad_manager, "_load_task_policy", AsyncMock(return_value=SimpleNamespace(daily_limit=10)))
    counter = SimpleNamespace(id=7, successful_views=0, rewards=0, last_view_at=None)
    monkeypatch.setattr(ad_manager, "_lock_daily_counter", AsyncMock(return_value=counter))
    claim = AsyncMock(return_value=result)
    daily = AsyncMock(return_value=result)
    total = AsyncMock(return_value=result)
    monkeypatch.setattr(ad_manager.crud, "insert_provider_claim", claim)
    monkeypatch.setattr(ad_manager.crud, "reserve_daily_slot", daily)
    monkeypatch.setattr(ad_manager.crud, "reserve_task_slot", total)
    credit = AsyncMock(return_value={"replayed": False})
    monkeypatch.setattr(ad_manager, "confirm_ad_view_and_credit", credit)

    payload = {"done": done, "error": False, "event_id": "client-chosen"}
    with pytest.raises(ad_manager.AdManagerError) as denied:
        await ad_manager.client_complete(db, session_id=session_id, global_id="0000002002", payload=payload)
    assert denied.value.status_code == 403

    if not expects_reward:
        with pytest.raises(ad_manager.AdManagerError) as rejected:
            await ad_manager.client_complete(db, session_id=session_id, global_id="0000002001", payload=payload)
        assert rejected.value.code == "VERIFICATION_FAILED"
        credit.assert_not_awaited()
        daily.assert_not_awaited()
        assert counter.successful_views == 0
        return

    first = await ad_manager.client_complete(db, session_id=session_id, global_id="0000002001", payload=payload)
    repeat = await ad_manager.client_complete(db, session_id=session_id, global_id="0000002001", payload=payload)
    assert first.rewarded and repeat.rewarded
    claim.assert_awaited_once_with(db, "adsgram", "adsgram-client:" + session_id, session_id, 2001)
    daily.assert_awaited_once_with(db, counter.id, 10)
    total.assert_awaited_once_with(db, "ad-task")
    credit.assert_awaited_once_with(
        db, global_id=2001, task_code="ad-task", provider="adsgram",
        provider_ref=session_id, bonus_efhc=Decimal("0.01000000"),
        idempotency_key="ads-session:" + session_id,
    )
    assert counter.successful_views == counter.rewards == 1


async def test_unassigned_production_ad_never_selects_another_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    db = SimpleNamespace()
    monkeypatch.setattr(ad_manager, "_rate_limit_session_creation", AsyncMock())
    monkeypatch.setattr(ad_manager, "_load_task_policy", AsyncMock(return_value=SimpleNamespace(primary_provider=None)))
    attempts = AsyncMock()
    monkeypatch.setattr(ad_manager, "_record_attempt_and_check_limit", attempts)
    with pytest.raises(ad_manager.AdManagerError) as rejected:
        await ad_manager.create_session(db, global_id="0000002001", task_code="fixture",
                                        context=SimpleNamespace(), test_mode=False)
    assert rejected.value.code == "NOT_CONFIGURED"
    attempts.assert_not_awaited()
