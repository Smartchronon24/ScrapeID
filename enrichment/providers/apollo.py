"""Apollo.io People Match adapter.

Docs: https://docs.apollo.io/reference/people-enrichment
Apollo matches mainly on email and returns no confidence score, so one is computed here from
how well the returned person agrees with the input (name and city). The pipeline applies
MIN_CONFIDENCE and REQUIRED_FIELDS to the result.

NOTE: field mapping is written against the public docs and must be verified on the first
real call (see tests/fixtures/apollo_*.json for the assumed response shape).
"""

import re
from typing import Any

import httpx

from ..config import EnrichmentSettings
from ..models import Contact, EnrichedProfile, EnrichmentResult, EnrichmentStatus
from ._mapping import as_dict, clean_str
from .base import HttpProvider, ProviderError, http_options, invalid_request
from .registry import ProviderSpec

APOLLO_MATCH_URL = "https://api.apollo.io/api/v1/people/match"

# Old and new names of Indian cities, so "Bangalore" and "Bengaluru" agree.
CITY_ALIASES = {
    "bangalore": "bengaluru",
    "bombay": "mumbai",
    "madras": "chennai",
    "calcutta": "kolkata",
    "gurgaon": "gurugram",
    "trivandrum": "thiruvananthapuram",
    "cochin": "kochi",
    "poona": "pune",
    "mysore": "mysuru",
    "baroda": "vadodara",
    "new delhi": "delhi",
}


def canonical_city(city: str | None) -> str | None:
    if not city:
        return None
    key = city.split(",")[0].strip().lower()
    return CITY_ALIASES.get(key, key)


def _name_tokens(name: str | None) -> set[str]:
    """Lowercase name parts, ignoring initials such as 'A.'"""
    return {t for t in re.split(r"[\s.]+", (name or "").lower()) if len(t) > 1}


def map_apollo_person(person: dict[str, Any]) -> EnrichedProfile:
    org = as_dict(person.get("organization"))
    parts = (clean_str(person.get("city")), clean_str(person.get("state")), clean_str(person.get("country")))
    location = ", ".join(p for p in parts if p)
    return EnrichedProfile(
        job_title=clean_str(person.get("title")),
        company=clean_str(org.get("name")),
        industry=clean_str(org.get("industry")),
        linkedin_url=clean_str(person.get("linkedin_url")),
        location=location or None,
    )


def score_match(contact: Contact, person: dict[str, Any]) -> int:
    """0-10 confidence that the returned person is the contact."""
    score = 8  # Apollo matched on the email address itself
    wanted, got = _name_tokens(contact.name), _name_tokens(clean_str(person.get("name")))
    if wanted and got:
        score += 1 if wanted & got else -3
    city_in, city_out = canonical_city(contact.city), canonical_city(clean_str(person.get("city")))
    if city_in and city_out:
        score += 1 if city_in == city_out else -1
    return max(0, min(10, score))


class ApolloProvider(HttpProvider):
    name = "apollo"

    def build_body(self, contact: Contact) -> dict[str, Any]:
        body: dict[str, Any] = {"email": contact.email}
        if contact.first_name:
            body["first_name"] = contact.first_name
        if contact.last_name:
            body["last_name"] = contact.last_name
        return body

    def enrich(self, contact: Contact) -> EnrichmentResult:
        if not contact.email:
            # Apollo cannot reliably match on phone alone; skip without spending a credit.
            return EnrichmentResult(
                status=EnrichmentStatus.INVALID_REQUEST, credits_used=0, error="apollo: an email address is required"
            )
        body = self.build_body(contact)
        response = self._send(
            lambda: self._client.post(
                APOLLO_MATCH_URL,
                json=body,
                headers={"x-api-key": self._api_key, "Content-Type": "application/json"},
            )
        )
        self._raise_for_account_errors(response)
        if response.status_code == 404:
            return EnrichmentResult(status=EnrichmentStatus.NOT_FOUND, credits_used=0)
        if response.status_code in (400, 422):
            return invalid_request(self.name, response)
        if response.status_code != 200:
            raise ProviderError(f"apollo: unexpected status {response.status_code}: {response.text[:200]}")
        payload = self._json(response)
        person = as_dict(payload.get("person"))
        if not person:
            return EnrichmentResult(status=EnrichmentStatus.NOT_FOUND, credits_used=0)
        return EnrichmentResult(
            status=EnrichmentStatus.MATCHED,
            confidence=score_match(contact, person),
            profile=map_apollo_person(person),
            credits_used=1,
            raw=payload,
        )


def _build(settings: EnrichmentSettings, client: httpx.Client | None) -> ApolloProvider:
    return ApolloProvider(settings.api_key_for("apollo"), **http_options(settings, client))


PROVIDER_SPEC = ProviderSpec(name="apollo", build=_build, summary="Apollo.io - People Match API (APOLLO_API_KEY)")
