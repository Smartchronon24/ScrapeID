"""Output: one JSON file per contact, plus an append-only audit log.

A database store can be added later with the same save() method.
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

    def path_for(self, record_id: str) -> Path:
        return self._dir / f"{record_id}.json"

    def save(self, record: EnrichmentRecord) -> Path:
        self._dir.mkdir(parents=True, exist_ok=True)
        path = self.path_for(record.id)
        path.write_text(record.model_dump_json(indent=2, exclude_none=True), encoding="utf-8")
        return path

    def load(self, record_id: str) -> EnrichmentRecord | None:
        path = self.path_for(record_id)
        if not path.exists():
            return None
        return EnrichmentRecord.model_validate_json(path.read_text(encoding="utf-8"))


class AuditLog:
    """JSON Lines log of every pipeline decision. Stores hashed keys, never contact details."""

    def __init__(self, path: Path, now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> None:
        self._path = path
        self._now = now

    def log(self, event: str, **fields: Any) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        entry = {"at": self._now().isoformat(), "event": event, **fields}
        with self._path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry) + "\n")
