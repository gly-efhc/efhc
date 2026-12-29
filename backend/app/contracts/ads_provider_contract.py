(
    'Provider descriptors and runtime configuration shared by ADS '
    'adapters and services.'
)
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any


@dataclass(frozen=True, slots=True)
class ProviderDescriptor:
    code: str
    display_name: str
    capabilities: frozenset[str]
    public_fields: tuple[str, ...]
    secret_fields: tuple[str, ...]
    env_fields: dict[str, str]
    verification_level: str
    verification_mode: str
    official_contract_status: str
    note: str
    required_public_fields: tuple[str, ...] = ()
    required_secret_fields: tuple[str, ...] = ()

    def schema(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for name in self.public_fields:
            rows.append({
                "name": name,
                "secret": False,  # nosec B105
                "required": name in self.required_public_fields,
            })
        for name in self.secret_fields:
            rows.append({
                "name": name,
                "secret": True,  # nosec B105
                "required": name in self.required_secret_fields,
            })
        return rows


@dataclass(slots=True)
class ProviderRuntimeConfig:
    descriptor: ProviderDescriptor
    enabled: bool
    priority: int
    miniapp_enabled: bool
    bot_enabled: bool
    rewarded_enabled: bool
    public: dict[str, Any]
    secret: dict[str, str]
    countries_allow: tuple[str, ...]
    countries_block: tuple[str, ...]
    languages_allow: tuple[str, ...]
    languages_block: tuple[str, ...]
    verification_level: str
    verification_mode: str
    health_status: str
    moderation_status: str | None
    last_success_at: datetime | None
    last_error_at: datetime | None
    last_error_code: str | None
    source: str

    @property
    def code(self) -> str:
        return str(self.descriptor.code)

    def is_configured(self) -> bool:
        for field in self.descriptor.required_public_fields:
            if not str(self.public.get(field, "") or "").strip():
                return False
        for field in self.descriptor.required_secret_fields:
            if not str(self.secret.get(field, "") or "").strip():
                return False
        return True

    def language_allowed(self, language: str) -> bool:
        lang = str(language or "en").strip()
        if self.languages_allow and lang not in self.languages_allow:
            return False
        return lang not in self.languages_block

    def country_allowed(self, country: str | None) -> bool:
        if not country:
            return True
        value = str(country).upper()
        if self.countries_allow and value not in self.countries_allow:
            return False
        return value not in self.countries_block


@dataclass(frozen=True, slots=True)
class ProviderReportDay:
    """One provider's report, not internal reward telemetry."""
    day: date
    impressions: int
    revenue_usd: Decimal
