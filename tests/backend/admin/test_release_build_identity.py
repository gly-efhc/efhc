"""Synthetic build identity without Docker socket or real provider calls."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.admin import (
    admin_observability_service as observability,
    admin_runtime_diagnostics_service as diagnostics,
)

SOURCE = "a" * 40
IMAGE = "sha256:" + "b" * 64


@pytest.mark.asyncio
async def test_production_image_requires_matching_baked_source(monkeypatch):
    monkeypatch.setattr(diagnostics, "_production", lambda: True)
    monkeypatch.setattr(diagnostics, "_packaged_source", lambda: SOURCE)
    host = AsyncMock(return_value={
        "source_sha": SOURCE, "image_digest": IMAGE,
    })
    monkeypatch.setattr(diagnostics, "_host", host)
    assert await diagnostics.read_release_build_identity() == (
        SOURCE, IMAGE,
    )
    host.assert_awaited_once_with("/telemetry/backend-image")
    for wrong in (
        None,
        {"source_sha": "c" * 40, "image_digest": IMAGE},
        {"source_sha": SOURCE, "image_digest": "latest"},
        {"source_sha": SOURCE, "image_digest": IMAGE, "extra": "bad"},
    ):
        host.return_value = wrong
        assert await diagnostics.read_release_build_identity() == (
            SOURCE, "",
        )
    monkeypatch.setattr(diagnostics, "_packaged_source", lambda: "")
    host.reset_mock()
    assert await diagnostics.read_release_build_identity() == ("", "")
    host.assert_not_awaited()


@pytest.mark.asyncio
async def test_test_render_identity_does_not_call_host(monkeypatch):
    monkeypatch.setattr(
        observability, "_settings",
        SimpleNamespace(
            env_normalized="test", ENV="test", BUILD_SHA=SOURCE,
            IMAGE_DIGEST=IMAGE,
        ),
    )
    no_host = AsyncMock(side_effect=AssertionError("host call"))
    monkeypatch.setattr(
        observability, "read_release_build_identity", no_host,
    )
    result = await observability.read_health()
    assert result.deployment["build_sha"] == SOURCE
    assert result.deployment["image_digest"] == IMAGE
    no_host.assert_not_awaited()
