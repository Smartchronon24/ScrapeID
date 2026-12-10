"""Abstract asynchronous interface shared by scraping engines."""

from abc import ABC, abstractmethod
from types import TracebackType
from typing import Self

from core.matcher import CandidateMatch
from core.models import RawProfileData, TargetQuery


class BaseEngine(ABC):
    """Interface for local and remote profile discovery and extraction engines."""

    async def __aenter__(self) -> Self:
        """Return this engine for use as an async context manager."""
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Close engine resources when leaving an async context."""
        await self.close()

    @abstractmethod
    async def search_profile(self, query: TargetQuery) -> list[CandidateMatch]:
        """Find profile candidates matching the supplied identity query."""
        raise NotImplementedError

    @abstractmethod
    async def scrape_profile(self, profile_url: str) -> RawProfileData:
        """Extract raw profile data from a profile URL."""
        raise NotImplementedError

    @abstractmethod
    async def close(self) -> None:
        """Release resources owned by the engine."""
        raise NotImplementedError
