"""Compatibility import identity for shared ADS provider contracts."""
from app.contracts.ads_provider_contract import ProviderDescriptor, ProviderRuntimeConfig
from app.services.ads.config_service import ProviderRuntimeConfig as LegacyRuntimeConfig
from app.services.ads.provider_registry import ProviderDescriptor as LegacyDescriptor


def test_provider_contract_identity_is_shared():
    assert ProviderRuntimeConfig is LegacyRuntimeConfig
    assert ProviderDescriptor is LegacyDescriptor
