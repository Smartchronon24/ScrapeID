"""Shared Pydantic data-transfer objects."""

from datetime import datetime, timezone
from typing import Any

from pydantic import AnyHttpUrl, BaseModel, Field


class IdentityQuery(BaseModel):
    """Seed identity attributes used to discover matching profiles."""

    name: str | None = None
    email: str | None = None
    phone: str | None = None
    company: str | None = None
    role: str | None = None
    location: str | None = None
    keywords: str | None = None


class TargetQuery(IdentityQuery):
    """Identity query accepted by engine search interfaces."""


class ProfileCandidate(BaseModel):
    """A discovered profile candidate and its optional match confidence."""

    platform: str
    profile_url: AnyHttpUrl
    display_name: str | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)


class SearchResult(ProfileCandidate):
    """Profile candidate returned from a search operation."""

    title: str = ""
    snippet: str = ""


class RawProfileData(BaseModel):
    """Unnormalized profile data returned from a scrape operation."""

    profile_url: str
    data: dict[str, Any] = Field(default_factory=dict)
    retrieved_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )


class ProfileResult(BaseModel):
    """Extracted profile data associated with a discovered candidate."""

    candidate: ProfileCandidate
    data: dict[str, Any] = Field(default_factory=dict)
    retrieved_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
