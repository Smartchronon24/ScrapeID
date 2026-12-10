"""Settings for the enrichment pipeline, loaded from environment variables or .env."""

from enum import Enum
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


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

    # Minimisation
    KEEP_FIELDS: list[str] = Field(default_factory=lambda: list(DEFAULT_KEEP_FIELDS))
    KEEP_RAW: bool = False

    # Normalisation
    DEFAULT_COUNTRY_CODE: str = "91"

    # Output locations (all git-ignored under data/)
    ENRICHMENT_OUTPUT_DIR: Path = Path("data/enriched")
    ENRICHMENT_STATE_DIR: Path = Path("data/state")

    # HTTP
    HTTP_TIMEOUT_SECONDS: float = 20.0
    HTTP_MAX_RETRIES: int = 2
