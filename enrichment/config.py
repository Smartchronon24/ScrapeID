"""Settings for the enrichment pipeline, loaded from environment variables or .env."""

from enum import Enum
from pathlib import Path
from typing import Annotated, Any

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from .models import EnrichedProfile


class ProviderName(str, Enum):
    """Supported enrichment providers."""

    MOCK = "mock"
    PDL = "pdl"
    APOLLO = "apollo"


DEFAULT_KEEP_FIELDS = (
    "job_title",
    "company",
    "industry",
    "skills",
    "education",
    "linkedin_url",
    "location",
)


class EnrichmentSettings(BaseSettings):
    """Pipeline configuration. Every value can be overridden in .env."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    ENRICHMENT_PROVIDER: ProviderName = ProviderName.MOCK
    PDL_API_KEY: str | None = None
    APOLLO_API_KEY: str | None = None

    # Safeguards
    MIN_CONFIDENCE: int = Field(default=6, ge=0, le=10)
    MONTHLY_CREDIT_CAP: int = Field(default=100, ge=0)
    PDL_REQUIRED_FIELDS: str = "job_title"
    NOT_FOUND_RETRY_DAYS: int = Field(default=90, ge=0)

    # Minimisation. In .env either KEEP_FIELDS=job_title,skills or a JSON list.
    KEEP_FIELDS: Annotated[list[str], NoDecode] = Field(default_factory=lambda: list(DEFAULT_KEEP_FIELDS))
    KEEP_RAW: bool = False

    # Normalisation and location hints
    DEFAULT_COUNTRY_CODE: str = "91"
    DEFAULT_COUNTRY: str = "india"

    # Output locations (all git-ignored under data/)
    ENRICHMENT_OUTPUT_DIR: Path = Path("data/enriched")
    ENRICHMENT_STATE_DIR: Path = Path("data/state")

    # HTTP
    HTTP_TIMEOUT_SECONDS: float = 20.0
    HTTP_MAX_RETRIES: int = 2

    @field_validator("ENRICHMENT_PROVIDER", mode="before")
    @classmethod
    def _provider_case_insensitive(cls, value: Any) -> Any:
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("KEEP_FIELDS", mode="before")
    @classmethod
    def _parse_keep_fields(cls, value: Any) -> Any:
        if isinstance(value, str):
            text = value.strip()
            if text.startswith("["):
                import json

                return json.loads(text)
            return [part.strip() for part in text.split(",") if part.strip()]
        return value

    @field_validator("KEEP_FIELDS")
    @classmethod
    def _known_fields_only(cls, value: list[str]) -> list[str]:
        unknown = sorted(set(value) - set(EnrichedProfile.model_fields))
        if unknown:
            allowed = ", ".join(EnrichedProfile.model_fields)
            raise ValueError(f"unknown KEEP_FIELDS {unknown}; allowed: {allowed}")
        return value
