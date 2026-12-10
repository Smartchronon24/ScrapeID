"""The interface every enrichment provider implements, plus shared HTTP helpers."""

import time
from abc import ABC, abstractmethod
from collections.abc import Callable

import httpx

from ..models import Contact, EnrichmentResult


class ProviderError(RuntimeError):
    """A provider call failed in a way that should not be retried for this contact."""


class AuthError(ProviderError):
    """The API key is missing, invalid or not permitted. Stops the run."""


class QuotaExceeded(ProviderError):
    """The provider account has no credits left. Stops the run."""


class EnrichmentProvider(ABC):
    """Contract shared by mock, PDL and Apollo.io adapters."""

    name: str = "base"

    @abstractmethod
    def enrich(self, contact: Contact) -> EnrichmentResult:
        """Look up one normalised, consented contact."""

    def close(self) -> None:  # pragma: no cover - default no-op
        """Release network resources."""


class HttpProvider(EnrichmentProvider):
    """Base for providers that call a JSON HTTP API, with retries on 429 / 5xx."""

    def __init__(
        self,
        api_key: str | None,
        *,
        client: httpx.Client | None = None,
        timeout: float = 20.0,
        max_retries: int = 2,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not api_key:
            raise AuthError(f"{self.name}: API key is not configured")
        self._api_key = api_key
        self._client = client or httpx.Client(timeout=timeout)
        self._owns_client = client is None
        self._max_retries = max_retries
        self._sleep = sleep

    def _send(self, request: Callable[[], httpx.Response]) -> httpx.Response:
        attempt = 0
        while True:
            try:
                response = request()
            except httpx.HTTPError as exc:
                if attempt >= self._max_retries:
                    raise ProviderError(f"{self.name}: network error: {exc}") from exc
            else:
                if response.status_code != 429 and response.status_code < 500:
                    return response
                if attempt >= self._max_retries:
                    return response
            attempt += 1
            self._sleep(min(2**attempt, 30))

    def _raise_for_account_errors(self, response: httpx.Response) -> None:
        if response.status_code in (401, 403):
            raise AuthError(f"{self.name}: authentication failed ({response.status_code})")
        if response.status_code == 402:
            raise QuotaExceeded(f"{self.name}: account is out of credits (402)")

    def close(self) -> None:
        if self._owns_client:
            self._client.close()
