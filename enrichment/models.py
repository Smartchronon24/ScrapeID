"""Data models shared by every stage of the pipeline."""

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class Contact(BaseModel):
    """A client to enrich. Normalised before it reaches a provider."""

    name: str | None = None
    email: str | None = None
    phone: str | None = None
    city: str | None = None
    consent: bool = False
    is_minor: bool = False

    @property
    def first_name(self) -> str | None:
        return self.name.split()[0] if self.name else None

    @property
    def last_name(self) -> str | None:
        parts = self.name.split() if self.name else []
        return " ".join(parts[1:]) if len(parts) > 1 else None


class EnrichmentStatus(str, Enum):
    MATCHED = "matched"
    NOT_FOUND = "not_found"
    LOW_CONFIDENCE = "low_confidence"
    INCOMPLETE = "incomplete"  # matched, but missing REQUIRED_FIELDS; retried later
    INVALID_REQUEST = "invalid_request"  # provider rejected the input; not retried, no charge
    ERROR = "error"  # temporary failure; retried on the next run


class EnrichedProfile(BaseModel):
    """Provider-independent profile. Every adapter maps its response into this shape."""

    job_title: str | None = None
    company: str | None = None
    industry: str | None = None
    skills: list[str] = Field(default_factory=list)
    education: list[str] = Field(default_factory=list)
    linkedin_url: str | None = None
    location: str | None = None

    def minimise(self, keep_fields: list[str]) -> dict[str, Any]:
        """Return only the approved fields, dropping empty values."""
        data = self.model_dump()
        return {k: v for k, v in data.items() if k in keep_fields and v not in (None, [], "")}


class EnrichmentResult(BaseModel):
    """What a provider returns for one contact."""

    status: EnrichmentStatus
    confidence: int | None = None
    profile: EnrichedProfile | None = None
    credits_used: int = 0
    raw: dict[str, Any] | None = None
    error: str | None = None


SCHEMA_VERSION = 1


class EnrichmentRecord(BaseModel):
    """What the pipeline stores for one contact. Same shape for every provider."""

    schema_version: int = SCHEMA_VERSION
    id: str
    input: Contact
    provider: str
    status: EnrichmentStatus
    confidence: int | None = None
    data: dict[str, Any] = Field(default_factory=dict)
    credits_used: int = 0
    error: str | None = None
    raw: dict[str, Any] | None = None
    retrieved_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
