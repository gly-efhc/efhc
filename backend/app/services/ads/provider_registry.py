(
    'Расширяемый реестр рекламных провайдеров EFHC.\n\nTasks и '
    'публичные страницы не знают provider-specific SDK/API. Реестр '
    'хранит\nтолько описание capability/config schema; runtime adapter '
    'выбирает AdManager.\n'
)

from __future__ import annotations

from typing import Final

from app.contracts.ads_provider_contract import ProviderDescriptor

PROVIDER_DESCRIPTORS: Final[dict[str, ProviderDescriptor]] = {
    "adsgram": ProviderDescriptor(
        code="adsgram",
        display_name="AdsGram",
        capabilities=frozenset(
            {"miniapp", "bot", "rewarded", "interstitial"}
        ),
        public_fields=("reward_block_id", "bot_block_id"),
        secret_fields=("bot_token",),
        env_fields={
            "enabled": "ADSGRAM_ENABLED",
            "reward_block_id": "ADSGRAM_REWARD_BLOCK_ID",
            "bot_enabled": "ADSGRAM_BOT_ENABLED",
            "bot_block_id": "ADSGRAM_BOT_BLOCK_ID",
            "bot_token": "ADSGRAM_BOT_TOKEN",  # nosec B105
        },
        verification_level="C",
        verification_mode="sdk_completion_plus_session",
        required_public_fields=("reward_block_id",),
        required_secret_fields=(),
        official_contract_status="VERIFIED_2026_08",
        note=(
            'Mini App Reward/Interstitial через официальный AdsGram '
            'SDK; bot API отдельно.'
        ),
    ),
    "monetag": ProviderDescriptor(
        code="monetag",
        display_name="Monetag",
        capabilities=frozenset(
            {"miniapp", "rewarded", "postback", "preload", "revenue"}
        ),
        public_fields=("rewarded_zone_id", "sdk_src"),
        secret_fields=("postback_secret",),
        env_fields={
            "enabled": "MONETAG_ENABLED",
            "rewarded_zone_id": "MONETAG_REWARDED_ZONE_ID",
            "postback_secret": "MONETAG_POSTBACK_SECRET",  # nosec B105
            "sdk_src": "MONETAG_SDK_SRC",
        },
        verification_level="B",
        verification_mode="server_postback_ymid",
        required_public_fields=("rewarded_zone_id", "sdk_src"),
        required_secret_fields=("postback_secret",),
        official_contract_status="VERIFIED_2026_08",
        note=(
            'Rewarded Interstitial/Popup; ymid связывает SDK call с '
            'server postback.'
        ),
    ),
    "richads": ProviderDescriptor(
        code="richads",
        display_name="RichAds",
        capabilities=frozenset(
            {"miniapp", "rewarded", "server_bid", "revenue"}
        ),
        public_fields=(
            "ssp_id",
            "publisher_id",
            "widget_id",
            "bid_floor",
        ),
        secret_fields=("api_key",),
        env_fields={
            "enabled": "RICHADS_ENABLED",
            "ssp_id": "RICHADS_SSP_ID",
            "publisher_id": "RICHADS_PUBLISHER_ID",
            "widget_id": "RICHADS_WIDGET_ID",
            "bid_floor": "RICHADS_BID_FLOOR",
        },
        verification_level="C",
        verification_mode="server_bid_plus_client_completion",
        required_public_fields=("ssp_id", "publisher_id"),
        required_secret_fields=(),
        official_contract_status="VERIFIED_2026_08",
        note=(
            'Telegram SSP interstitial video; motivated=true для '
            'rewarded flow.'
        ),
    ),
    "admaven": ProviderDescriptor(
        code="admaven",
        display_name="AdMaven",
        capabilities=frozenset({"miniapp", "rewarded", "postback"}),
        public_fields=("script_src", "report_tag_ids"),
        secret_fields=("api_key", "postback_secret"),
        env_fields={
            "enabled": "ADMAVEN_ENABLED",
            "api_key": "ADMAVEN_API_KEY",
            "postback_secret": "ADMAVEN_POSTBACK_SECRET",  # nosec B105
            "script_src": "ADMAVEN_SCRIPT_SRC",
        },
        verification_level="B",
        verification_mode="server_postback_click_id",
        required_public_fields=("script_src",),
        required_secret_fields=("postback_secret",),
        official_contract_status="VERIFIED_PARTIAL_2026_08",
        note=(
            'TMA task integration; CLICK_ID/postback correlation. '
            'Account-specific script is runtime config.'
        ),
    ),
    "adexium": ProviderDescriptor(
        code="adexium",
        display_name="Adexium",
        capabilities=frozenset(
            {"miniapp", "rewarded", "interstitial", "provider_check"}
        ),
        public_fields=("widget_id", "sdk_src", "report_widget_id"),
        secret_fields=("api_key",),
        env_fields={
            "enabled": "ADEXIUM_ENABLED",
            "widget_id": "ADEXIUM_WIDGET_ID",
            "sdk_src": "ADEXIUM_SDK_SRC",
        },
        verification_level="C",
        verification_mode="sdk_completion_plus_server_task_check",
        required_public_fields=("widget_id", "sdk_src"),
        required_secret_fields=(),
        official_contract_status="VERIFIED_2026_08",
        note=(
            'Manual widget mode + adPlaybackCompleted; backend '
            'task/check повышает доверие.'
        ),
    ),
    "tads": ProviderDescriptor(
        code="tads",
        display_name="TADS",
        capabilities=frozenset({"miniapp", "rewarded"}),
        public_fields=("widget_id", "sdk_src"),
        secret_fields=(),
        env_fields={
            "enabled": "TADS_ENABLED",
            "widget_id": "TADS_WIDGET_ID",
            "sdk_src": "TADS_SDK_SRC",
        },
        verification_level="D",
        verification_mode="publisher_contract_required",
        required_public_fields=("widget_id", "sdk_src"),
        required_secret_fields=(),
        official_contract_status="CABINET_CONTRACT_REQUIRED",
        note=(
            'Rewarded publisher adapter подготовлен; точный '
            'SDK/callback задаётся после выдачи кабинетом.'
        ),
    ),
    "mybid": ProviderDescriptor(
        code="mybid",
        display_name="MyBid",
        capabilities=frozenset({"miniapp", "rewarded"}),
        public_fields=("widget_id", "sdk_src"),
        secret_fields=(),
        env_fields={
            "enabled": "MYBID_ENABLED",
            "widget_id": "MYBID_WIDGET_ID",
            "sdk_src": "MYBID_SDK_SRC",
        },
        verification_level="D",
        verification_mode="publisher_contract_required",
        required_public_fields=("widget_id", "sdk_src"),
        required_secret_fields=(),
        official_contract_status="CABINET_CONTRACT_REQUIRED",
        note=(
            'Rewarded Video capability подтверждена; точный runtime '
            'contract не выдумывается до кабинета.'
        ),
    ),
    "builtin_timer": ProviderDescriptor(
        code="builtin_timer",
        display_name="Технический таймер EFHC",
        capabilities=frozenset({"diagnostics"}),
        public_fields=("min_view_sec",),
        secret_fields=("secret",),
        env_fields={
            "enabled": "ADS_BUILTIN_TIMER_ENABLED",
            "secret": "ADS_BUILTIN_SECRET",  # nosec B105
            "min_view_sec": "ADS_BUILTIN_MIN_VIEW_SEC",
        },
        verification_level="D",
        verification_mode="dev_hmac_timer",
        required_public_fields=("min_view_sec",),
        required_secret_fields=("secret",),
        official_contract_status="DEV_CI_ONLY",
        note=(
            'Не рекламная сеть; запрещён в production mediation и '
            'production EFHCb reward.'
        ),
    ),
}

PRODUCTION_PROVIDER_CODES: Final[tuple[str, ...]] = (
    "monetag",
    "adsgram",
    "richads",
    "tads",
    "mybid",
    "admaven",
    "adexium",
)


# Historical provider codes remain available for reports. Only verified
# runtime
# adapters participate in mediation; incomplete integrations are not
# adapters.
UNAVAILABLE_PROVIDER_CODES: Final[frozenset[str]] = frozenset(
    {"tads", "mybid"}
)
RUNTIME_PROVIDER_CODES: Final[tuple[str, ...]] = tuple(
    code
    for code in PRODUCTION_PROVIDER_CODES
    if code not in UNAVAILABLE_PROVIDER_CODES
)

# The approved Admin catalog is independent of historical/runtime
# providers.
# Pending cards are configuration only; no SDK or reward authority is
# implied.
PENDING_PROVIDER_DESCRIPTORS: Final[dict[str, ProviderDescriptor]] = {
    "gigapub": ProviderDescriptor(
        code="gigapub",
        display_name="GigaPub",
        capabilities=frozenset({"miniapp", "rewarded"}),
        public_fields=(
            "project_id",
            "partner_id",
        ),
        secret_fields=("api_key",),
        env_fields={},
        verification_level="D",
        verification_mode="publisher_contract_required",
        required_public_fields=("project_id",),
        required_secret_fields=(),
        official_contract_status="PENDING_RUNTIME_INTEGRATION",
        note="Подключение через кабинет; https://docs.giga.pub/integration-guide.html",
    ),
    "cleanads": ProviderDescriptor(
        code="cleanads",
        display_name="CleanAds",
        capabilities=frozenset({"miniapp", "rewarded"}),
        public_fields=("placement_id",),
        secret_fields=("callback_secret",),
        env_fields={},
        verification_level="D",
        verification_mode="publisher_contract_required",
        required_public_fields=("placement_id",),
        required_secret_fields=("callback_secret",),
        official_contract_status="PENDING_RUNTIME_INTEGRATION",
        note="Подключение через кабинет; https://cleanads.ai/docs",
    ),
    "adloop": ProviderDescriptor(
        code="adloop",
        display_name="Adloop",
        capabilities=frozenset({"miniapp", "rewarded"}),
        public_fields=("ad_unit_id",),
        secret_fields=(),
        env_fields={},
        verification_level="D",
        verification_mode="publisher_contract_required",
        required_public_fields=("ad_unit_id",),
        required_secret_fields=(),
        official_contract_status="PENDING_RUNTIME_INTEGRATION",
        note="Подключение через кабинет; https://adloopnetwork.com/guide",
    ),
    "adsun": ProviderDescriptor(
        code="adsun",
        display_name="Adsun",
        capabilities=frozenset({"miniapp", "rewarded"}),
        public_fields=("reward_block_id",),
        secret_fields=("postback_secret",),
        env_fields={},
        verification_level="D",
        verification_mode="publisher_contract_required",
        required_public_fields=("reward_block_id",),
        required_secret_fields=("postback_secret",),
        official_contract_status="PENDING_RUNTIME_INTEGRATION",
        note="Подключение через кабинет; https://adsun.io/sdk",
    ),
}

TON_PROVIDER_CODES: Final[tuple[str, ...]] = (
    "adsgram",
    "monetag",
    "adexium",
    "gigapub",
    "cleanads",
    "adloop",
    "adsun",
)


def get_descriptor(code: str) -> ProviderDescriptor:
    key = str(code or "").strip().lower()
    if key in PENDING_PROVIDER_DESCRIPTORS:
        return PENDING_PROVIDER_DESCRIPTORS[key]
    try:
        return PROVIDER_DESCRIPTORS[key]
    except KeyError as exc:
        raise ValueError("UNKNOWN_PROVIDER") from exc


def is_pending_integration(descriptor: ProviderDescriptor) -> bool:
    return descriptor.official_contract_status in {
        "CABINET_CONTRACT_REQUIRED",
        "PENDING_RUNTIME_INTEGRATION",
    }
