(
    'AdsGram Mini App Rewarded adapter по официальному '
    '``Adsgram.init/show``.'
)

from __future__ import annotations

from typing import Any

from app.contracts.ads_provider_contract import ProviderRuntimeConfig
from app.integrations.ads.base import (
    AdContext,
    ProviderPreparation,
    ProviderVerification,
)
from app.integrations.ads.common import (
    basic_eligibility,
    normalized_provider_error,
)

def sanitize_adsgram_lifecycle(value: object) -> dict[str, Any] | None:
    """Diagnostic categories only; never evidence of completion or reward."""
    if not isinstance(value, dict) or value.get("source") != "adsgram_sdk":
        return None
    duration = value.get("elapsed_ms")
    if type(duration) is not int or not 0 <= duration <= 180_000:
        return None
    flags = ("started", "sdk_error_event", "media_csp_blocked", "sdk_skip_event", "sdk_reward_event")
    if any(type(value.get(key)) is not bool for key in flags):
        return None
    state = value.get("state")
    if state not in (None, "load", "render", "playing", "destroy"):
        return None
    if any(value.get(key) is not None and type(value.get(key)) is not bool for key in ("done", "error")):
        return None
    return {
        "source": "adsgram_sdk", "elapsed_ms": duration,
        **{key: value[key] for key in flags}, "state": state,
        "done": value.get("done"), "error": value.get("error"),
    }


class AdsGramAdapter:
    code = "adsgram"

    def is_configured(self, config: ProviderRuntimeConfig) -> bool:
        return bool(config.is_configured())

    def is_eligible(
        self,
        config: ProviderRuntimeConfig,
        context: AdContext,
        *,
        surface: str = "miniapp",
    ) -> tuple[bool, str | None]:
        eligible, reason = basic_eligibility(
            config, context, surface=surface
        )
        return bool(eligible), str(
            reason
        ) if reason is not None else None

    async def prepare(
        self,
        config: ProviderRuntimeConfig,
        context: AdContext,
        *,
        session_id: str,
        task_code: str,
        placement: str | None = None,
        required_format: str = "rewarded",
    ) -> ProviderPreparation:
        _ = context, task_code, required_format
        return ProviderPreparation(
            provider=self.code,
            provider_ref=session_id,
            public_config={
                "adapter": "adsgram",
                "format": "rewarded",
                "block_id": str(
                    placement or config.public["reward_block_id"]
                ),
                "debug": bool(context.test_mode),
            },
        )

    async def verify_callback(
        self,
        config: ProviderRuntimeConfig,
        payload: dict[str, Any],
        *,
        session_id: str,
    ) -> ProviderVerification:
        _ = config
        # Official rewarded show() resolution is the approved client
        # signal. It is not a cryptographic, independent provider proof.
        # Do not accept truthy strings or caller-selected event IDs.
        lifecycle = sanitize_adsgram_lifecycle(payload.get("sdk_lifecycle"))
        completed = (
            payload.get("done") is True
            and payload.get("error") is False
            and payload.get("shown") is True
            and payload.get("completed") is True
        )
        if "sdk_lifecycle" in payload and lifecycle is None:
            completed = False
        if lifecycle is not None and (
            lifecycle["done"] is not True
            or lifecycle["error"] is not False
            or lifecycle["sdk_skip_event"] is True
            or lifecycle["sdk_error_event"] is True
            or lifecycle["media_csp_blocked"] is True
        ):
            completed = False
        event_id = f"adsgram-client:{session_id}"
        return ProviderVerification(
            provider=self.code,
            provider_event_id=event_id,
            verified=completed,
            completed=completed,
            valued=None,
            metadata={
                "source": "sdk_completion",
                **({"sdk_lifecycle": lifecycle} if lifecycle is not None else {}),
            },
        )

    def normalize_error(self, error: object) -> str:
        return str(normalized_provider_error(error))
