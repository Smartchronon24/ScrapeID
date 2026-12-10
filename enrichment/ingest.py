"""Loading contacts from a CSV file.

Expected columns (case-insensitive): name, email, phone, city, consent, and optionally age or minor.
"""

import csv
from collections.abc import Iterator
from pathlib import Path

from .models import Contact

_TRUE = {"1", "true", "yes", "y", "agreed", "opt-in", "optin"}


def parse_bool(value: str | None) -> bool:
    return (value or "").strip().lower() in _TRUE


def _is_minor(row: dict[str, str]) -> bool:
    if "minor" in row and row["minor"].strip():
        return parse_bool(row["minor"])
    age = (row.get("age") or "").strip()
    if age.isdigit():
        return int(age) < 18
    return False


def read_csv(path: Path) -> Iterator[Contact]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            row = {(k or "").strip().lower(): (v or "") for k, v in row.items()}
            yield Contact(
                name=row.get("name") or None,
                email=row.get("email") or None,
                phone=row.get("phone") or None,
                city=row.get("city") or None,
                consent=parse_bool(row.get("consent")),
                is_minor=_is_minor(row),
            )
