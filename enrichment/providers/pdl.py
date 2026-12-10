"""People Data Labs Person Enrichment adapter.

Docs: https://docs.peopledatalabs.com/docs/person-enrichment-api
Billing: charged only for matches (HTTP 200). "min_likelihood" and "required" make PDL return
404 (no charge) for weak or incomplete matches.

NOTE: field mapping is written against the public docs and must be verified on the first
real call (see tests/fixtures/pdl_*.json for the assumed response shape).
"""

from typing import Any

from ..models import Contact, EnrichedProfile, EnrichmentResult, EnrichmentStatus
from .base import HttpProvider, ProviderError, invalid_request

PDL_ENRICH_URL = "https://api.peopledatalabs.com/v5/person/enrich"


def _str(value: Any) -> str | None:
    """PDL can return booleans for fields not included in a plan; keep strings only."""
    return value.strip() if isinstance(value, str) and value.strip() else None


def _str_list(value: Any) -> list[str]:
    """Lists can also arrive as booleans (plan-restricted fields); keep string items only."""
    return [v.strip() for v in value if isinstance(v, str) and v.strip()] if isinstance(value, list) else []


def _education(items: Any) -> list[str]:
    result: list[str] = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        school_info = item.get("school")
        school = _str(school_info.get("name")) if isinstance(school_info, dict) else None
        degrees = _str_list(item.get("degrees"))
        majors = _str_list(item.get("majors"))
        detail = ", ".join(degrees + majors)
        if school:
            result.append(f"{school} ({detail})" if detail else school)
    return result


def map_pdl_person(data: dict[str, Any]) -> EnrichedProfile:
    linkedin = _str(data.get("linkedin_url"))
    if linkedin and not linkedin.startswith("http"):
        linkedin = "https://" + linkedin
    return EnrichedProfile(
        job_title=_str(data.get("job_title")),
        company=_str(data.get("job_company_name")),
        industry=_str(data.get("industry")) or _str(data.get("job_company_industry")),
        skills=_str_list(data.get("skills")),
        education=_education(data.get("education")),
        linkedin_url=linkedin,
        location=_str(data.get("location_name")),
    )


class PDLProvider(HttpProvider):
    name = "pdl"

    def __init__(
        self,
        api_key: str | None,
        *,
        min_confidence: int = 6,
        required: str = "job_title",
        country: str | None = "india",
        **kw,
    ) -> None:
        super().__init__(api_key, **kw)
        self._min_confidence = min_confidence
        self._required = required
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
        data = body.get("data")
        return EnrichmentResult(
            status=EnrichmentStatus.MATCHED,
            confidence=body.get("likelihood"),
            profile=map_pdl_person(data if isinstance(data, dict) else {}),
            credits_used=1,
            raw=body,
        )
