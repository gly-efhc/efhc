from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from app.integrations.ads.adsgram import AdsGramAdapter, sanitize_adsgram_lifecycle
from app.services.ads import ad_manager

pytestmark = pytest.mark.asyncio


def valid_lifecycle() -> dict[str, object]:
    return {
        "source": "adsgram_sdk", "elapsed_ms": 12500, "started": True,
        "sdk_error_event": False, "media_csp_blocked": True,
        "sdk_skip_event": False, "sdk_reward_event": True,
        "state": "playing", "done": True, "error": False,
    }


async def test_lifecycle_is_categorical_not_reward_evidence() -> None:
    value = valid_lifecycle()
    assert sanitize_adsgram_lifecycle({**value, "url": "not retained"}) == value
    assert sanitize_adsgram_lifecycle({**value, "state": "untrusted"}) is None
    assert sanitize_adsgram_lifecycle({**value, "elapsed_ms": 180001}) is None
    verification = await AdsGramAdapter().verify_callback(
        Mock(), {"done": False, "error": True, "sdk_lifecycle": value}, session_id="fixture",
    )
    assert verification.verified is False
    assert verification.completed is False
    assert verification.metadata["sdk_lifecycle"] == value


async def test_client_failure_metadata_keeps_only_safe_lifecycle(monkeypatch: pytest.MonkeyPatch) -> None:
    session = SimpleNamespace(actual_provider="adsgram", status="provider_selected")
    monkeypatch.setattr(ad_manager, "_lock_owned_session", AsyncMock(return_value=session))
    append = AsyncMock()
    monkeypatch.setattr(ad_manager, "_append_event", append)
    monkeypatch.setattr(ad_manager, "_view", lambda value: value)
    db = SimpleNamespace(commit=AsyncMock())
    metadata = {"reason": "PLAYBACK_FAILED", "sdk_lifecycle": {**valid_lifecycle(), "url": "not retained"}}
    await ad_manager.record_client_telemetry(db, session_id="fixture", global_id="0000000001",
        event_type="client_failure", metadata=metadata)
    assert append.await_args.kwargs["metadata"] == {"reason": "PLAYBACK_FAILED", "sdk_lifecycle": valid_lifecycle()}
    assert session.status == "provider_selected"
    db.commit.assert_awaited_once()


@pytest.mark.parametrize(("updates","completed"), [
    ({}, True),
    ({"done": "true"}, False),
    ({"error": 0}, False),
    ({"shown": False}, False),
    ({"completed": False}, False),
    ({"sdk_lifecycle": {"source": "other"}}, True),
    ({"sdk_lifecycle": {**valid_lifecycle(), "media_csp_blocked": False, "elapsed_ms": 120}}, True),
    ({"sdk_lifecycle": {**valid_lifecycle(), "sdk_skip_event": True, "sdk_error_event": True}}, True),
    ({"done": False, "error": False, "completed": False, "sdk_lifecycle": {**valid_lifecycle(), "sdk_skip_event": True}}, False),
    ({"done": False, "error": True, "completed": False}, False),
])
async def test_official_sdk_boolean_result_has_canonical_session_event(updates, completed):
    payload = {"done": True, "error": False, "shown": True, "completed": True,
               "event_id": "caller-controlled", **updates}
    result = await AdsGramAdapter().verify_callback(Mock(), payload, session_id="owned-session")
    assert result.completed is completed
    assert result.verified is completed
    assert result.provider_event_id == "adsgram-client:owned-session"
