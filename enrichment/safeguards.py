"""Cost and duplication safeguards: a lookup cache and a monthly credit ledger.

Both are scoped by provider, so results and credits from the mock provider never block or
count against a real provider account.
"""

import json
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

# Results that may change over time and are retried after NOT_FOUND_RETRY_DAYS.
RETRYABLE_STATUSES = {"not_found", "low_confidence", "incomplete"}


class StateFileError(RuntimeError):
    """A state file (cache / ledger) is corrupted or unreadable."""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise StateFileError(f"{path} is corrupted ({exc}). Fix or delete it; deleting it resets that safeguard.") from exc
    if not isinstance(data, dict):
        raise StateFileError(f"{path} has an unexpected format. Fix or delete it.")
    return data


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)  # atomic: a crash never leaves a half-written file


class LookupCache:
    """Remembers which contacts were already looked up with a provider, so nobody is paid for twice."""

    def __init__(
        self,
        path: Path,
        provider: str,
        *,
        retry_days: int = 90,
        now: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._path = path
        self._provider = provider
        self._retry = timedelta(days=retry_days)
        self._now = now
        self._all = _read_json(path)
        self._data: dict[str, Any] = self._all.setdefault(provider, {})

    def lookup(self, keys: list[str]) -> dict[str, Any] | None:
        """Return the cached entry for any of the keys, unless it has expired."""
        for key in keys:
            entry = self._data.get(key)
            if entry is None:
                continue
            if entry["status"] in RETRYABLE_STATUSES:
                age = self._now() - datetime.fromisoformat(entry["at"])
                if age >= self._retry:
                    continue
            return entry
        return None

    def lookup_match_from_other_provider(self, keys: list[str]) -> tuple[str, dict[str, Any]] | None:
        """Find a successful match for any of the keys made by a different provider."""
        for provider, entries in self._all.items():
            if provider == self._provider or not isinstance(entries, dict):
                continue
            for key in keys:
                entry = entries.get(key)
                if entry is not None and entry.get("status") == "matched":
                    return provider, entry
        return None

    def has(self, keys: list[str] | str) -> bool:
        return self.lookup([keys] if isinstance(keys, str) else keys) is not None

    def put(self, keys: list[str], status: str, record_id: str) -> None:
        entry = {"status": status, "id": record_id, "at": self._now().isoformat()}
        for key in keys:
            self._data[key] = entry
        _write_json(self._path, self._all)


class CreditLedger:
    """Counts credits used per provider per calendar month (UTC) and enforces MONTHLY_CREDIT_CAP.

    Provider billing cycles may not follow calendar months; keep the cap below the plan limit.
    """

    def __init__(self, path: Path, cap: int, provider: str = "default", now: Callable[[], datetime] = _utcnow) -> None:
        self._path = path
        self.cap = cap
        self._now = now
        self._all = _read_json(path)
        self._data: dict[str, int] = self._all.setdefault(provider, {})

    def _month(self) -> str:
        return self._now().strftime("%Y-%m")

    def used(self) -> int:
        return int(self._data.get(self._month(), 0))

    def remaining(self) -> int:
        return max(0, self.cap - self.used())

    def can_spend(self, credits: int = 1) -> bool:
        return self.used() + credits <= self.cap

    def add(self, credits: int) -> None:
        if credits <= 0:
            return
        month = self._month()
        self._data[month] = int(self._data.get(month, 0)) + credits
        _write_json(self._path, self._all)
