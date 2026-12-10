"""Provider adapters.

Each module in this package that defines PROVIDER_SPEC is registered automatically.
To add a provider, copy _template.py to <name>.py and fill it in; see README "Adding a provider".
"""

from .base import AuthError, EnrichmentProvider, HttpProvider, ProviderError, QuotaExceeded
from .registry import ProviderSpec, available, get_provider, register, unregister

__all__ = [
    "AuthError",
    "EnrichmentProvider",
    "HttpProvider",
    "ProviderError",
    "ProviderSpec",
    "QuotaExceeded",
    "available",
    "get_provider",
    "register",
    "unregister",
]


def __getattr__(name: str):
    """Lazy access to the built-in adapter classes (e.g. `from enrichment.providers import PDLProvider`)."""
    lazy = {
        "MockProvider": ".mock",
        "PDLProvider": ".pdl",
        "ApolloProvider": ".apollo",
    }
    if name in lazy:
        import importlib

        return getattr(importlib.import_module(lazy[name], __name__), name)
    raise AttributeError(name)
