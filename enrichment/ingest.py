"""Loading contacts from a CSV file.

Required columns: consent, and at least one of email / phone. Optional: name, city, age or minor.
Common header variants are accepted (e.g. "E-mail", "Mobile", "Full Name", "Location").
"""

import csv
import re
from pathlib import Path

from .models import Contact

_TRUE = {"1", "true", "yes", "y", "agreed", "agree", "opt-in", "optin", "opted in", "consented"}

_ALIASES = {
    "name": {"name", "full name", "fullname", "client name", "student name"},
    "email": {"email", "e-mail", "email address", "mail", "email id"},
    "phone": {"phone", "phone number", "mobile", "mobile number", "contact", "contact number", "whatsapp", "number"},
    "city": {"city", "location", "town"},
    "consent": {"consent", "marketing consent", "opt in", "opt-in", "agreed"},
    "age": {"age"},
    "minor": {"minor", "is minor", "under 18"},
}


class CsvFormatError(ValueError):
    """The CSV cannot be used as input (missing columns, unreadable encoding)."""


def parse_bool(value: str | None) -> bool:
    """Only explicit agreement counts as consent; blank or unknown values mean no."""
    return (value or "").strip().lower() in _TRUE


def _canonical(header: str) -> str | None:
    key = re.sub(r"[\s_]+", " ", (header or "").strip().lower())
    for canonical, names in _ALIASES.items():
        if key in names:
            return canonical
    return None


def _is_minor(row: dict[str, str]) -> bool:
    if row.get("minor", "").strip():
        return parse_bool(row["minor"])
    match = re.search(r"\d+", row.get("age", ""))
    return bool(match) and int(match.group()) < 18


def _read_text(path: Path) -> str:
    for encoding in ("utf-8-sig", "cp1252"):  # Excel on Windows often saves cp1252
        try:
            return path.read_text(encoding=encoding)
        except UnicodeDecodeError:
            continue
    raise CsvFormatError(f"{path}: unreadable encoding; save the file as 'CSV UTF-8'")


def read_csv(path: Path) -> list[Contact]:
    text = _read_text(path)
    reader = csv.DictReader(text.splitlines())
    mapping = {h: _canonical(h) for h in reader.fieldnames or []}
    present = {c for c in mapping.values() if c}
    if not present & {"email", "phone"}:
        raise CsvFormatError(f"{path}: needs an 'email' or 'phone' column (found: {reader.fieldnames})")
    if "consent" not in present:
        raise CsvFormatError(f"{path}: needs a 'consent' column (yes/no) so only consented clients are enriched")

    contacts: list[Contact] = []
    for raw in reader:
        row = {mapping[k]: (v or "") for k, v in raw.items() if k in mapping and mapping[k]}
        if not any(v.strip() for v in row.values()):
            continue  # blank line
        contacts.append(
            Contact(
                name=row.get("name") or None,
                email=row.get("email") or None,
                phone=row.get("phone") or None,
                city=row.get("city") or None,
                consent=parse_bool(row.get("consent")),
                is_minor=_is_minor(row),
            )
        )
    return contacts
