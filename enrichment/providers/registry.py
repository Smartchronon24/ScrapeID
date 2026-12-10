"""Provider registry.

Every adapter module in this package exposes a PROVIDER_SPEC. Modules are discovered
automatically, so adding a provider means adding one file; no core code changes.
Modules whose names start with "_" (such as _template.py) are skipped.
"""

import importlib
import pkgutil
from collections.abc import Callable
from dataclasses import dataclass

import httpx

from ..config import EnrichmentSettings
from .base import EnrichmentProvider


@dataclass(frozen=True)
class ProviderSpec:
    """How to build a provider from settings."""

    name: str
    build: Callable[[EnrichmentSettings, httpx.Client | None], EnrichmentProvider]
    summary: str = ""
    requires_api_key: bool = True


_REGISTRY: dict[str, ProviderSpec] = {}
_SKIP = {"base", "registry"}
_discovered = False


def register(spec: ProviderSpec) -> None:
    """Register a provider. Re-registering the same name with a different spec is an error."""
    existing = _REGISTRY.get(spec.name)
    if existing is not None and existing != spec:
        raise ValueError(f"provider {spec.name!r} is already registered")
    _REGISTRY[spec.name] = spec


def unregister(name: str) -> None:
    _REGISTRY.pop(name, None)


def discover() -> None:
    """Import every adapter module in this package and register its PROVIDER_SPEC."""
    global _discovered
    if _discovered:
        return
    package = importlib.import_module(__package__)
    for module_info in pkgutil.iter_modules(package.__path__):
        if module_info.name.startswith("_") or module_info.name in _SKIP:
            continue
        module = importlib.import_module(f"{__package__}.{module_info.name}")
        spec = getattr(module, "PROVIDER_SPEC", None)
        if isinstance(spec, ProviderSpec):
            register(spec)
    _discovered = True


def available() -> dict[str, ProviderSpec]:
    discover()
    return dict(sorted(_REGISTRY.items()))


def get_provider(settings: EnrichmentSettings, client: httpx.Client | None = None) -> EnrichmentProvider:
    """Build the provider named by ENRICHMENT_PROVIDER."""
    specs = available()
    spec = specs.get(settings.ENRICHMENT_PROVIDER)
    if spec is None:
        raise ValueError(
            f"unknown provider {settings.ENRICHMENT_PROVIDER!r}; available: {', '.join(specs)}"
        )
    return spec.build(settings, client)
