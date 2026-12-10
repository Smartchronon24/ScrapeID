"""Cost and duplication safeguards: a lookup cache and a monthly credit ledger."""

import json
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _read_json(path: Path) -> dict[str, Any]:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {}


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)


class LookupCache:
    """Remembers which contacts were already looked up, so nobody is paid for twice."""

    def __init__(self, path: Path, now: Callable[[], datetime] = _utcnow) -> None:
        self._path = path
        self._now = now
        self._data = _read_json(path)

    def has(self, key: str) -> bool:
        return key in self._data

    def get(self, key: str) -> dict[str, Any] | None:
        return self._data.get(key)

    def put(self, key: str, status: str, provider: str) -> None:
        self._data[key] = {"status": status, "provider": provider, "at": self._now().isoformat()}
        _write_json(self._path, self._data)

    def remove(self, key: str) -> None:
        if self._data.pop(key, None) is not None:
            _write_json(self._path, self._data)


class CreditLedger:
    """Counts credits used per calendar month and enforces MONTHLY_CREDIT_CAP."""

    def __init__(self, path: Path, cap: int, now: Callable[[], datetime] = _utcnow) -> None:
        self._path = path
        self.cap = cap
        self._now = now
        self._data = _read_json(path)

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
        _write_json(self._path, self._data)
