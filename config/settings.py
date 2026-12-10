"""Environment-backed application settings."""

from enum import Enum
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class EngineType(str, Enum):
    """Supported scraping engines."""

    LOCAL_PLAYWRIGHT = "LOCAL_PLAYWRIGHT"
    REMOTE_API = "REMOTE_API"


class Settings(BaseSettings):
    """Configuration loaded from environment variables and an optional .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    DEFAULT_ENGINE: EngineType = EngineType.LOCAL_PLAYWRIGHT
    AUTH_STATE_PATH: Path = Path(".auth/state.json")
    OUTPUT_DIR: Path = Path("data")
    LINKEDIN_USERNAME: str | None = None
    LINKEDIN_PASSWORD: str | None = None
    TAVILY_API_KEY: str | None = None
    FIRECRAWL_API_KEY: str | None = None
    FIRECRAWL_PROFILE_NAME: str = "scrapeid-linkedin"
    HEADLESS: bool = False
    LOG_LEVEL: str = "INFO"


settings = Settings()
