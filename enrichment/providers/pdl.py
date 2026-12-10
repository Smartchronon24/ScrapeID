"""People Data Labs Person Enrichment adapter.

Docs: https://docs.peopledatalabs.com/docs/person-enrichment-api
Billing: charged only for matches (HTTP 200). The generic MIN_CONFIDENCE and REQUIRED_FIELDS
settings are also sent to PDL ("min_likelihood", "required"), so weak or incomplete matches come
back as 404 and are not charged. The pipeline still re-checks both for consistency.

NOTE: field mapping is written against the public docs and must be verified on the first
real call (see tests/fixtures/pdl_*.json for the assumed response shape).
"""

from typing import Any

import httpx

from ..config import EnrichmentSettings
from ..models import Contact, EnrichedProfile, EnrichmentResult, EnrichmentStatus
from ._mapping import as_dict, clean_str, clean_str_list, ensure_https
from .base import HttpProvider, ProviderError, http_options, invalid_request
from .registry import ProviderSpec

PDL_ENRICH_URL = "https://api.peopledatalabs.com/v5/person/enrich"

# EnrichedProfile field -> PDL field, for the "required" parameter.
PDL_FIELD_NAMES = {
    "job_title": "job_title",
    "company": "job_company_name",
    "industry": "industry",
    "skills": "skills",
    "education": "education",
    "linkedin_url": "linkedin_url",
    "location": "location_name",
}


def _education(items: Any) -> list[str]:
    result: list[str] = []
    for item in items if isinstance(items, list) else []:
        item = as_dict(item)
        school = clean_str(as_dict(item.get("school")).get("name"))
        detail = ", ".join(clean_str_list(item.get("degrees")) + clean_str_list(item.get("majors")))
        if school:
            result.append(f"{school} ({detail})" if detail else school)
    return result


def map_pdl_person(data: dict[str, Any]) -> EnrichedProfile:
    return EnrichedProfile(
        job_title=clean_str(data.get("job_title")),
        company=clean_str(data.get("job_company_name")),
        industry=clean_str(data.get("industry")) or clean_str(data.get("job_company_industry")),
        skills=clean_str_list(data.get("skills")),
        education=_education(data.get("education")),
        linkedin_url=ensure_https(data.get("linkedin_url")),
        location=clean_str(data.get("location_name")),
    )


class PDLProvider(HttpProvider):
    name = "pdl"

    def __init__(
        self,
        api_key: str | None,
        *,
        min_confidence: int = 6,
        required: list[str] | str | None = ("job_title",),
        country: str | None = "india",
        **kw,
    ) -> None:
        super().__init__(api_key, **kw)
        self._min_confidence = min_confidence
        fields = [required] if isinstance(required, str) else list(required or [])
        self._required = " AND ".join(PDL_FIELD_NAMES.get(f, f) for f in fields)
        self._country = country

    def build_params(self, contact: Contact) -> dict[str, Any]:
        params: dict[str, Any] = {"min_likelihood": self._min_confidence, "titlecase": "true"}
        if self._required:
            params["required"] = self._required
        if contact.email:
            params["email"] = contact.email
        if contact.phone:
            params["phone"] = contact.phone
        if contact.name:
            params["name"] = contact.name
        if contact.city:
            params["locality"] = contact.city
        if self._country:
            params["country"] = self._country  # disambiguates common names and city names
        return params

    def enrich(self, contact: Contact) -> EnrichmentResult:
        params = self.build_params(contact)
        response = self._send(
            lambda: self._client.get(PDL_ENRICH_URL, params=params, headers={"X-Api-Key": self._api_key})
        )
        self._raise_for_account_errors(response)
        if response.status_code == 404:
            return EnrichmentResult(status=EnrichmentStatus.NOT_FOUND, credits_used=0)
        if response.status_code in (400, 422):
            return invalid_request(self.name, response)
        if response.status_code != 200:
            raise ProviderError(f"pdl: unexpected status {response.status_code}: {response.text[:200]}")
        body = self._json(response)
        likelihood = body.get("likelihood")
        return EnrichmentResult(
            status=EnrichmentStatus.MATCHED,
            confidence=likelihood if isinstance(likelihood, int) else None,
            profile=map_pdl_person(as_dict(body.get("data"))),
            credits_used=1,
            raw=body,
        )


def _build(settings: EnrichmentSettings, client: httpx.Client | None) -> PDLProvider:
    return PDLProvider(
        settings.api_key_for("pdl"),
        min_confidence=settings.MIN_CONFIDENCE,
        required=settings.REQUIRED_FIELDS,
        country=settings.DEFAULT_COUNTRY or None,
        **http_options(settings, client),
    )


PROVIDER_SPEC = ProviderSpec(name="pdl", build=_build, summary="People Data Labs - Person Enrichment API (PDL_API_KEY)")
