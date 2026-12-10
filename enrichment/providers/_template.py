"""Template for a new provider adapter.

How to add a provider (no other code needs to change):
  1. Copy this file to enrichment/providers/<name>.py (no leading underscore).
  2. Fill in the URL, request and field mapping below.
  3. Put the key in .env as <NAME>_API_KEY and set ENRICHMENT_PROVIDER=<name>.
  4. Add a case for it in tests/test_provider_contract.py (simulated responses) and run pytest.

Rules every adapter follows (see EnrichmentProvider in base.py):
  - Map the response into EnrichedProfile; never return provider-specific shapes.
  - Report confidence on a 0-10 scale (or None). Do not filter on MIN_CONFIDENCE or
    REQUIRED_FIELDS yourself; the pipeline does that for every provider. You may also send
    them to the API if it supports server-side filtering (saves credits, as PDL does).
  - credits_used = what the provider actually charged; NOT_FOUND normally costs 0.
  - 401/403 -> AuthError, 402 -> QuotaExceeded (via _raise_for_account_errors),
    400/422 -> invalid_request(), other failures -> ProviderError.
"""

from typing import Any

import httpx

from ..config import EnrichmentSettings
from ..models import Contact, EnrichedProfile, EnrichmentResult, EnrichmentStatus
from ._mapping import as_dict, clean_str, clean_str_list, ensure_https
from .base import HttpProvider, ProviderError, http_options, invalid_request
from .registry import ProviderSpec

EXAMPLE_URL = "https://api.example.com/v1/person/match"


def map_person(person: dict[str, Any]) -> EnrichedProfile:
    return EnrichedProfile(
        job_title=clean_str(person.get("title")),
        company=clean_str(as_dict(person.get("company")).get("name")),
        industry=clean_str(person.get("industry")),
        skills=clean_str_list(person.get("skills")),
        education=[],
        linkedin_url=ensure_https(person.get("linkedin")),
        location=clean_str(person.get("location")),
    )


class ExampleProvider(HttpProvider):
    name = "example"

    def enrich(self, contact: Contact) -> EnrichmentResult:
        payload = {"email": contact.email, "phone": contact.phone, "name": contact.name}
        response = self._send(
            lambda: self._client.post(EXAMPLE_URL, json=payload, headers={"Authorization": f"Bearer {self._api_key}"})
        )
        self._raise_for_account_errors(response)
        if response.status_code == 404:
            return EnrichmentResult(status=EnrichmentStatus.NOT_FOUND, credits_used=0)
        if response.status_code in (400, 422):
            return invalid_request(self.name, response)
        if response.status_code != 200:
            raise ProviderError(f"{self.name}: unexpected status {response.status_code}")
        body = self._json(response)
        person = as_dict(body.get("person"))
        if not person:
            return EnrichmentResult(status=EnrichmentStatus.NOT_FOUND, credits_used=0)
        return EnrichmentResult(
            status=EnrichmentStatus.MATCHED,
            confidence=None,  # or the provider's score converted to 0-10
            profile=map_person(person),
            credits_used=1,
            raw=body,
        )


def _build(settings: EnrichmentSettings, client: httpx.Client | None) -> ExampleProvider:
    return ExampleProvider(settings.api_key_for("example"), **http_options(settings, client))


PROVIDER_SPEC = ProviderSpec(name="example", build=_build, summary="Example provider (EXAMPLE_API_KEY)")
