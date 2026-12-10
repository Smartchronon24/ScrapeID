"""Apollo.io People Match adapter.

Docs: https://docs.apollo.io/reference/people-enrichment
Apollo matches mainly on email and has no built-in confidence threshold, so a score is computed
here from how well the returned person agrees with the input (name and city).

NOTE: field mapping is written against the public docs and must be verified on the first
real call (see tests/fixtures/apollo_*.json for the assumed response shape).
"""

import re
from typing import Any

from ..models import Contact, EnrichedProfile, EnrichmentResult, EnrichmentStatus
from .base import HttpProvider, ProviderError, invalid_request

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


def _str(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def canonical_city(city: str | None) -> str | None:
    if not city:
        return None
    key = city.split(",")[0].strip().lower()
    return CITY_ALIASES.get(key, key)


def _name_tokens(name: str | None) -> set[str]:
    """Lowercase name parts, ignoring initials such as 'A.'"""
    return {t for t in re.split(r"[\s.]+", (name or "").lower()) if len(t) > 1}


def map_apollo_person(person: dict[str, Any]) -> EnrichedProfile:
    org = person.get("organization")
    org = org if isinstance(org, dict) else {}
    location = ", ".join(p for p in (_str(person.get("city")), _str(person.get("state")), _str(person.get("country"))) if p)
    return EnrichedProfile(
        job_title=_str(person.get("title")),
        company=_str(org.get("name")),
        industry=_str(org.get("industry")),
        skills=[],
        education=[],
        linkedin_url=_str(person.get("linkedin_url")),
        location=location or None,
    )


def score_match(contact: Contact, person: dict[str, Any]) -> int:
    """0-10 confidence that the returned person is the contact."""
    score = 8  # Apollo matched on the email address itself
    wanted, got = _name_tokens(contact.name), _name_tokens(_str(person.get("name")))
    if wanted and got:
        score += 1 if wanted & got else -3
    city_in, city_out = canonical_city(contact.city), canonical_city(_str(person.get("city")))
    if city_in and city_out:
        score += 1 if city_in == city_out else -1
    return max(0, min(10, score))


class ApolloProvider(HttpProvider):
    name = "apollo"

    def __init__(self, api_key: str | None, *, min_confidence: int = 6, **kw) -> None:
        super().__init__(api_key, **kw)
        self._min_confidence = min_confidence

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
        person = payload.get("person")
        if not isinstance(person, dict) or not person:
            return EnrichmentResult(status=EnrichmentStatus.NOT_FOUND, credits_used=0)
        confidence = score_match(contact, person)
        if confidence < self._min_confidence:
            return EnrichmentResult(status=EnrichmentStatus.LOW_CONFIDENCE, confidence=confidence, credits_used=1, raw=payload)
        return EnrichmentResult(
            status=EnrichmentStatus.MATCHED,
            confidence=confidence,
            profile=map_apollo_person(person),
            credits_used=1,
            raw=payload,
        )
