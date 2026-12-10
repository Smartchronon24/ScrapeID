"""People Data Labs Person Enrichment adapter.

Docs: https://docs.peopledatalabs.com/docs/person-enrichment-api
Billing: charged only for matches (HTTP 200). "min_likelihood" and "required" make PDL return
404 (no charge) for weak or incomplete matches.

NOTE: field mapping is written against the public docs and must be verified on the first
real call (see tests/fixtures/pdl_*.json for the assumed response shape).
"""

from typing import Any

from ..models import Contact, EnrichedProfile, EnrichmentResult, EnrichmentStatus
from .base import HttpProvider, ProviderError

PDL_ENRICH_URL = "https://api.peopledatalabs.com/v5/person/enrich"


def _str(value: Any) -> str | None:
    """PDL can return booleans for fields not included in a plan; keep strings only."""
    return value.strip() if isinstance(value, str) and value.strip() else None


def _education(items: Any) -> list[str]:
    result: list[str] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        school = _str((item.get("school") or {}).get("name"))
        degrees = [d for d in item.get("degrees") or [] if isinstance(d, str)]
        majors = [m for m in item.get("majors") or [] if isinstance(m, str)]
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
        skills=[s for s in data.get("skills") or [] if isinstance(s, str)],
        education=_education(data.get("education")),
        linkedin_url=linkedin,
        location=_str(data.get("location_name")),
    )


class PDLProvider(HttpProvider):
    name = "pdl"

    def __init__(self, api_key: str | None, *, min_confidence: int = 6, required: str = "job_title", **kw) -> None:
        super().__init__(api_key, **kw)
        self._min_confidence = min_confidence
        self._required = required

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
            params["location"] = contact.city
        return params

    def enrich(self, contact: Contact) -> EnrichmentResult:
        params = self.build_params(contact)
        response = self._send(
            lambda: self._client.get(PDL_ENRICH_URL, params=params, headers={"X-Api-Key": self._api_key})
        )
        self._raise_for_account_errors(response)
        if response.status_code == 404:
            return EnrichmentResult(status=EnrichmentStatus.NOT_FOUND, credits_used=0)
        if response.status_code != 200:
            raise ProviderError(f"pdl: unexpected status {response.status_code}: {response.text[:200]}")
        body = response.json()
        return EnrichmentResult(
            status=EnrichmentStatus.MATCHED,
            confidence=body.get("likelihood"),
            profile=map_pdl_person(body.get("data") or {}),
            credits_used=1,
            raw=body,
        )
