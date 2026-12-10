"""Offline provider that returns fake records, for development until real access is approved.

It behaves like a provider with a server-side confidence threshold (as PDL does): weak
matches come back as not found and are not charged.
"""

import json
from pathlib import Path

import httpx

from ..config import EnrichmentSettings
from ..models import Contact, EnrichedProfile, EnrichmentResult, EnrichmentStatus
from .base import EnrichmentProvider
from .registry import ProviderSpec

DEFAULT_FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "mock_profiles.json"


class MockProvider(EnrichmentProvider):
    """Looks contacts up by email or phone in a JSON fixture file. No network, no cost."""

    name = "mock"

    def __init__(self, fixtures_path: Path = DEFAULT_FIXTURES, min_confidence: int = 6) -> None:
        entries = json.loads(fixtures_path.read_text(encoding="utf-8"))
        self._by_key: dict[str, dict] = {}
        for entry in entries:
            for key in entry.get("match_on", []):
                self._by_key[key.lower()] = entry
        self._min_confidence = min_confidence
        self.calls = 0

    def enrich(self, contact: Contact) -> EnrichmentResult:
        self.calls += 1
        entry = self._by_key.get((contact.email or "").lower()) or self._by_key.get(contact.phone or "")
        if entry is None:
            return EnrichmentResult(status=EnrichmentStatus.NOT_FOUND, credits_used=0)
        confidence = int(entry.get("likelihood", 8))
        if confidence < self._min_confidence:
            return EnrichmentResult(status=EnrichmentStatus.NOT_FOUND, confidence=confidence, credits_used=0)
        return EnrichmentResult(
            status=EnrichmentStatus.MATCHED,
            confidence=confidence,
            profile=EnrichedProfile(**entry["profile"]),
            credits_used=1,
            raw=entry,
        )


def _build(settings: EnrichmentSettings, client: httpx.Client | None) -> MockProvider:
    return MockProvider(min_confidence=settings.MIN_CONFIDENCE)


PROVIDER_SPEC = ProviderSpec(
    name="mock", build=_build, summary="Offline fake data for development (no key, no cost)", requires_api_key=False
)
