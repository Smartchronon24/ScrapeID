"""The interface every enrichment provider implements, plus shared HTTP helpers."""

import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any

import httpx

from ..models import Contact, EnrichmentResult, EnrichmentStatus

MAX_BACKOFF_SECONDS = 60


class ProviderError(RuntimeError):
    """A temporary provider failure. The contact is recorded as an error and retried next run."""


class AuthError(ProviderError):
    """The API key is missing, invalid or not permitted. Stops the run."""


class QuotaExceeded(ProviderError):
    """The provider account has no credits left. Stops the run."""


class EnrichmentProvider(ABC):
    """The contract every provider adapter implements.

    enrich() receives a normalised, consented contact and must return an EnrichmentResult:
      - MATCHED with a provider-independent EnrichedProfile and confidence on a 0-10 scale
        (None if the provider gives no score). The pipeline applies MIN_CONFIDENCE and
        REQUIRED_FIELDS uniformly, so adapters do not need to filter results themselves.
      - NOT_FOUND with credits_used=0 when the provider has no match (and does not charge).
      - INVALID_REQUEST when the provider rejects the input (never retried).
      - credits_used = what the provider actually charged for this call.
    It raises AuthError / QuotaExceeded for account problems (stops the run) and
    ProviderError for temporary failures (recorded as error, retried next run).
    """

    name: str = "base"

    @abstractmethod
    def enrich(self, contact: Contact) -> EnrichmentResult:
        """Look up one normalised, consented contact."""

    def close(self) -> None:  # pragma: no cover - default no-op
        """Release network resources."""


def http_options(settings: Any, client: httpx.Client | None) -> dict[str, Any]:
    """Standard HttpProvider keyword arguments taken from EnrichmentSettings."""
    return {"client": client, "timeout": settings.HTTP_TIMEOUT_SECONDS, "max_retries": settings.HTTP_MAX_RETRIES}


def invalid_request(provider: str, response: httpx.Response) -> EnrichmentResult:
    """400 / 422: the provider rejected this input. Not charged and not retried."""
    return EnrichmentResult(
        status=EnrichmentStatus.INVALID_REQUEST,
        credits_used=0,
        error=f"{provider}: request rejected ({response.status_code}): {response.text[:200]}",
    )


class HttpProvider(EnrichmentProvider):
    """Base for providers that call a JSON HTTP API, with retries on network errors, 429 and 5xx."""

    def __init__(
        self,
        api_key: str | None,
        *,
        client: httpx.Client | None = None,
        timeout: float = 20.0,
        max_retries: int = 2,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not api_key or not api_key.strip():
            raise AuthError(f"{self.name}: API key is not configured")
        self._api_key = api_key.strip()
        self._client = client or httpx.Client(timeout=timeout)
        self._owns_client = client is None
        self._max_retries = max_retries
        self._sleep = sleep

    @staticmethod
    def _retry_delay(response: httpx.Response | None, attempt: int) -> float:
        if response is not None:
            header = response.headers.get("Retry-After", "")
            if header.strip().isdigit():
                return min(float(header), MAX_BACKOFF_SECONDS)
        return float(min(2**attempt, MAX_BACKOFF_SECONDS))

    def _send(self, request: Callable[[], httpx.Response]) -> httpx.Response:
        attempt = 0
        while True:
            response: httpx.Response | None = None
            try:
                response = request()
            except httpx.HTTPError as exc:
                if attempt >= self._max_retries:
                    raise ProviderError(f"{self.name}: network error: {exc}") from exc
            else:
                if response.status_code != 429 and response.status_code < 500:
                    return response
                if attempt >= self._max_retries:
                    if response.status_code == 429:
                        raise ProviderError(f"{self.name}: rate limited (429) after {attempt + 1} attempts")
                    raise ProviderError(f"{self.name}: server error ({response.status_code})")
            attempt += 1
            self._sleep(self._retry_delay(response, attempt))

    def _raise_for_account_errors(self, response: httpx.Response) -> None:
        if response.status_code in (401, 403):
            raise AuthError(f"{self.name}: authentication failed ({response.status_code}); check the API key and plan")
        if response.status_code == 402:
            raise QuotaExceeded(f"{self.name}: account is out of credits (402)")

    def _json(self, response: httpx.Response) -> dict[str, Any]:
        try:
            body = response.json()
        except ValueError as exc:
            raise ProviderError(f"{self.name}: response was not valid JSON") from exc
        if not isinstance(body, dict):
            raise ProviderError(f"{self.name}: unexpected response shape")
        return body

    def close(self) -> None:
        if self._owns_client:
            self._client.close()
