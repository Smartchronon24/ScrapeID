"""Provider adapters and the factory that picks one from settings."""

import httpx

from ..config import EnrichmentSettings, ProviderName
from .apollo import ApolloProvider
from .base import AuthError, EnrichmentProvider, ProviderError, QuotaExceeded
from .mock import MockProvider
from .pdl import PDLProvider

__all__ = [
    "ApolloProvider",
    "AuthError",
    "EnrichmentProvider",
    "MockProvider",
    "PDLProvider",
    "ProviderError",
    "QuotaExceeded",
    "get_provider",
]


def get_provider(settings: EnrichmentSettings, client: httpx.Client | None = None) -> EnrichmentProvider:
    """Build the provider named by ENRICHMENT_PROVIDER."""
    common = {"client": client, "timeout": settings.HTTP_TIMEOUT_SECONDS, "max_retries": settings.HTTP_MAX_RETRIES}
    match settings.ENRICHMENT_PROVIDER:
        case ProviderName.MOCK:
            return MockProvider(min_confidence=settings.MIN_CONFIDENCE)
        case ProviderName.PDL:
            return PDLProvider(
                settings.PDL_API_KEY,
                min_confidence=settings.MIN_CONFIDENCE,
                required=settings.PDL_REQUIRED_FIELDS,
                country=settings.DEFAULT_COUNTRY or None,
                **common,
            )
        case ProviderName.APOLLO:
            return ApolloProvider(settings.APOLLO_API_KEY, min_confidence=settings.MIN_CONFIDENCE, **common)
    raise ValueError(f"unknown provider: {settings.ENRICHMENT_PROVIDER}")
