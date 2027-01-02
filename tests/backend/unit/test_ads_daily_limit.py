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


def adsgram_fixture(monkeypatch: pytest.MonkeyPatch, *, env: str = "prod", enabled: bool = False):
    monkeypatch.setattr(ad_manager, "settings", SimpleNamespace(
        env_normalized=env, ADS_TEST_SDK_REWARD_ENABLED=enabled, ADS_ENABLED=True,
    ))
    session_id = "test-adsgram-session"
    session = SimpleNamespace(
        session_id=session_id, global_id=2001, task_code="ad-task",
        actual_provider="adsgram", primary_provider="adsgram",
        provider_public_config={"adapter": "adsgram", "format": "rewarded", "block_id": "42", "debug": False},
        provider_ref=session_id, reward_snapshot_efhcb=Decimal("0.01000000"),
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
    cfg = SimpleNamespace(
        verification_mode="sdk_completion_plus_session", verification_level="C",
        enabled=True, miniapp_enabled=True, rewarded_enabled=True,
        is_configured=lambda: True,
    )
    monkeypatch.setattr(ad_manager, "load_provider_config", AsyncMock(return_value=cfg))
    monkeypatch.setattr(ad_manager, "_append_event", AsyncMock())
    policy = SimpleNamespace(daily_limit=10, primary_provider="adsgram", total_limit=None)
    monkeypatch.setattr(ad_manager, "_load_task_policy", AsyncMock(return_value=policy))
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
    return SimpleNamespace(db=db, session=session, cfg=cfg, policy=policy, counter=counter,
                           claim=claim, daily=daily, total=total, credit=credit)


def sdk_completion(**extra: object) -> dict[str, object]:
    return {"done": True, "error": False, "shown": True, "completed": True,
            "event_id": "client-chosen", "amount": "999999", "global_id": "0000002002", **extra}


@pytest.mark.parametrize(
    ("env", "enabled", "done", "expects_reward"),
    [
        ("local", True, True, True),
        ("local", False, True, False),
        ("prod", False, True, True),
        ("prod", True, True, True),
        ("prod", False, False, False),
    ],
)
async def test_adsgram_standard_completion_is_owner_scoped_and_credits_once(
    env: str, enabled: bool, done: bool, expects_reward: bool, monkeypatch: pytest.MonkeyPatch,
) -> None:
    f = adsgram_fixture(monkeypatch, env=env, enabled=enabled)
    session_id = f.session.session_id
    payload = sdk_completion(done=done)
    with pytest.raises(ad_manager.AdManagerError) as denied:
        await ad_manager.client_complete(f.db, session_id=session_id, global_id="0000002002", payload=payload)
    assert denied.value.status_code == 403

    if not expects_reward:
        with pytest.raises(ad_manager.AdManagerError) as rejected:
            await ad_manager.client_complete(f.db, session_id=session_id, global_id="0000002001", payload=payload)
        assert rejected.value.code == "VERIFICATION_FAILED"
        f.credit.assert_not_awaited()
        f.daily.assert_not_awaited()
        assert f.counter.successful_views == 0
        return

    first = await ad_manager.client_complete(f.db, session_id=session_id, global_id="0000002001", payload=payload)
    repeat = await ad_manager.client_complete(f.db, session_id=session_id, global_id="0000002001", payload=payload)
    assert first.rewarded and repeat.rewarded
    f.claim.assert_awaited_once_with(f.db, "adsgram", "adsgram-client:" + session_id, session_id, 2001)
    f.daily.assert_awaited_once_with(f.db, f.counter.id, 10)
    f.total.assert_awaited_once_with(f.db, "ad-task")
    f.credit.assert_awaited_once_with(
        f.db, global_id=2001, task_code="ad-task", provider="adsgram",
        provider_ref=session_id, bonus_efhc=Decimal("0.01000000"),
        idempotency_key="ads-session:" + session_id,
    )
    assert f.counter.successful_views == f.counter.rewards == 1


@pytest.mark.parametrize("case", [
    "debug", "test_mode", "disabled_provider", "disabled_miniapp", "disabled_reward",
    "wrong_contract", "wrong_level", "wrong_provider", "changed_task", "expired", "historical",
    "noncanonical_ref", "failed", "bad_completion", "skip", "sdk_error",
])
async def test_adsgram_rejects_unqualified_session_or_completion(monkeypatch, case):
    f = adsgram_fixture(monkeypatch)
    payload = sdk_completion()
    if case == "debug":
        f.session.provider_public_config["debug"] = True
    elif case == "test_mode":
        f.session.test_mode = True
    elif case == "disabled_provider":
        f.cfg.enabled = False
    elif case == "disabled_miniapp":
        f.cfg.miniapp_enabled = False
    elif case == "disabled_reward":
        f.cfg.rewarded_enabled = False
    elif case == "wrong_contract":
        f.cfg.verification_mode = "sdk_completion_plus_server_task_check"
    elif case == "wrong_level":
        f.cfg.verification_level = "B"
    elif case == "wrong_provider":
        f.session.primary_provider = "monetag"
    elif case == "changed_task":
        f.policy.primary_provider = "monetag"
    elif case == "expired":
        f.session.expires_at = ad_manager._now() - timedelta(seconds=1)
    elif case == "historical":
        f.session.completed_at = ad_manager._now()
        f.session.status = "completed"
        f.session.failure_code = "VERIFICATION_FAILED"
    elif case == "noncanonical_ref":
        f.session.provider_ref = "different"
    elif case == "failed":
        f.session.status = "failed"
    elif case == "bad_completion":
        payload["done"] = "true"
    elif case in {"skip", "sdk_error"}:
        payload.update(done=False, error=case == "sdk_error", completed=False)
        payload["sdk_lifecycle"] = {
            "source": "adsgram_sdk", "elapsed_ms": 1000, "started": True,
            "sdk_error_event": case == "sdk_error", "media_csp_blocked": False,
            "sdk_skip_event": case == "skip", "sdk_reward_event": False,
            "state": "destroy", "done": False, "error": case == "sdk_error",
        }
    with pytest.raises(ad_manager.AdManagerError):
        await ad_manager.client_complete(f.db, session_id=f.session.session_id, global_id="0000002001", payload=payload)
    f.claim.assert_not_awaited()
    f.daily.assert_not_awaited()
    f.total.assert_not_awaited()
    f.credit.assert_not_awaited()


def pending_fixture(monkeypatch, f):
    result = Mock()
    result.scalars.return_value = [f.session.session_id]
    monkeypatch.setattr(ad_manager.crud, "read_pending_reward_sessions", AsyncMock(return_value=result))
    return result


@pytest.mark.parametrize("denial", ["daily", "total", "claim"])
async def test_adsgram_denied_reward_never_recovered_by_scheduler(monkeypatch, denial):
    f = adsgram_fixture(monkeypatch)
    no_row = Mock()
    no_row.scalar_one_or_none.return_value = None
    if denial == "daily":
        f.daily.return_value = no_row
    elif denial == "total":
        f.total.return_value = no_row
    else:
        f.claim.return_value = no_row
        existing = Mock()
        existing.scalar_one.return_value = SimpleNamespace(session_id="different", global_id=2002)
        monkeypatch.setattr(ad_manager.crud, "lock_provider_claim", AsyncMock(return_value=existing))
    with pytest.raises(ad_manager.AdManagerError):
        await ad_manager.client_complete(f.db, session_id=f.session.session_id, global_id="0000002001", payload=sdk_completion())
    assert f.session.verified_at is not None
    assert f.session.status in {"failed", "fraud_rejected"}
    pending_fixture(monkeypatch, f)
    result = await ad_manager.reconcile_due_ad_rewards(f.db)
    assert result["credited"] == 0
    f.credit.assert_not_awaited()


@pytest.mark.parametrize("claim_matches", [True, False])
async def test_adsgram_scheduler_requires_both_reservations_and_owned_claim(monkeypatch, claim_matches):
    f = adsgram_fixture(monkeypatch)
    s = f.session
    s.status = "verified"
    s.completed_at = s.verified_at = ad_manager._now()
    s.reward_slot_reserved_at = s.task_slot_reserved_at = ad_manager._now()
    pending_fixture(monkeypatch, f)
    claim = Mock()
    claim.scalar_one_or_none.return_value = SimpleNamespace(
        session_id=s.session_id if claim_matches else "other", global_id=s.global_id,
    )
    monkeypatch.setattr(ad_manager.crud, "lock_provider_claim", AsyncMock(return_value=claim))
    result = await ad_manager.reconcile_due_ad_rewards(f.db)
    assert result["credited"] == int(claim_matches)
    assert f.credit.await_count == int(claim_matches)
    f.daily.assert_not_awaited()
    f.total.assert_not_awaited()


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
