"""Settings for the enrichment pipeline, loaded from environment variables or .env.

Nothing here is specific to one provider. Provider API keys follow the convention
<PROVIDER>_API_KEY (e.g. PDL_API_KEY), so a new provider needs no change in this file.
"""

import json
import os
from pathlib import Path
from typing import Annotated, Any

from dotenv import dotenv_values
from pydantic import AliasChoices, Field, PrivateAttr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from .models import EnrichedProfile

DEFAULT_KEEP_FIELDS = tuple(EnrichedProfile.model_fields)


def _parse_field_list(value: Any) -> Any:
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("["):
            return json.loads(text)
        return [part.strip() for part in text.split(",") if part.strip()]
    return value


def _check_profile_fields(value: list[str], setting: str) -> list[str]:
    unknown = sorted(set(value) - set(EnrichedProfile.model_fields))
    if unknown:
        allowed = ", ".join(EnrichedProfile.model_fields)
        raise ValueError(f"unknown {setting} {unknown}; allowed: {allowed}")
    return value


class EnrichmentSettings(BaseSettings):
    """Pipeline configuration. Every value can be overridden in .env."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    _read_dotenv: bool = PrivateAttr(default=True)

    def __init__(self, **values: Any) -> None:
        reads_dotenv = values.get("_env_file", ".env") is not None
        super().__init__(**values)
        self._read_dotenv = reads_dotenv  # EnrichmentSettings(_env_file=None) never touches .env

    # Which adapter to use; see `python -m enrichment --list-providers`.
    ENRICHMENT_PROVIDER: str = "mock"

    # API keys are not declared here: each provider reads <PROVIDER>_API_KEY via api_key_for().

    # Match quality, applied the same way to every provider
    MIN_CONFIDENCE: int = Field(default=6, ge=0, le=10)
    REQUIRED_FIELDS: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["job_title"],
        validation_alias=AliasChoices("REQUIRED_FIELDS", "PDL_REQUIRED_FIELDS"),  # old name still accepted
    )

    # Cost safeguards
    MONTHLY_CREDIT_CAP: int = Field(default=100, ge=0)
    NOT_FOUND_RETRY_DAYS: int = Field(default=90, ge=0)
    # When migrating providers: do not pay again for contacts another provider already matched.
    REUSE_MATCHES_FROM_OTHER_PROVIDERS: bool = False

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

    @field_validator("KEEP_FIELDS", "REQUIRED_FIELDS", mode="before")
    @classmethod
    def _parse_lists(cls, value: Any) -> Any:
        return _parse_field_list(value)

    @field_validator("KEEP_FIELDS")
    @classmethod
    def _known_keep_fields(cls, value: list[str]) -> list[str]:
        return _check_profile_fields(value, "KEEP_FIELDS")

    @field_validator("REQUIRED_FIELDS")
    @classmethod
    def _known_required_fields(cls, value: list[str]) -> list[str]:
        return _check_profile_fields(value, "REQUIRED_FIELDS")

    def api_key_for(self, provider: str) -> str | None:
        """Return <PROVIDER>_API_KEY from settings, the environment, or .env (in that order)."""
        name = f"{provider.upper()}_API_KEY"
        value = getattr(self, name, None) or os.environ.get(name)
        if not value and self._read_dotenv and Path(".env").exists():
            value = dotenv_values(".env").get(name)
        return value.strip() if isinstance(value, str) and value.strip() else None
