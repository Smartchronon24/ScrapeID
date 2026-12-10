"""Output: one JSON file per contact (in a folder per provider), plus an append-only audit log.

Records from the mock provider go to <output>/mock/ so fake data never mixes with real data.
A database store can be added later with the same save() / load() methods.
"""

import json
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .models import EnrichmentRecord


class JsonStore:
    def __init__(self, directory: Path) -> None:
        self._dir = directory

    def path_for(self, provider: str, record_id: str) -> Path:
        return self._dir / provider / f"{record_id}.json"

    def save(self, record: EnrichmentRecord) -> Path:
        path = self.path_for(record.provider, record.id)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(record.model_dump_json(indent=2, exclude_none=True), encoding="utf-8")
        tmp.replace(path)
        return path

    def load(self, provider: str, record_id: str) -> EnrichmentRecord | None:
        path = self.path_for(provider, record_id)
        if not path.exists():
            return None
        try:
            return EnrichmentRecord.model_validate_json(path.read_text(encoding="utf-8"))
        except ValueError:
            return None  # unreadable record; the cache entry still prevents a paid re-lookup


class AuditLog:
    """JSON Lines log of every pipeline decision. Stores hashed keys, never contact details."""

    def __init__(self, path: Path, now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> None:
        self._path = path
        self._now = now

    def log(self, event: str, **fields: Any) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        entry = {"at": self._now().isoformat(), "event": event, **{k: v for k, v in fields.items() if v is not None}}
        with self._path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry) + "\n")
