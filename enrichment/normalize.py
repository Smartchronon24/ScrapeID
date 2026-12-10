"""Cleaning and validation of contact details before any provider call."""

import hashlib
import re

from .models import Contact

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$")
_MULTI_SPLIT = re.compile(r"[;,/|\s]+")


class InvalidContact(ValueError):
    """Raised when a contact cannot be used for enrichment. The text before ':' is the audit reason."""


def normalise_email(email: str | None) -> str | None:
    """Lowercase and validate. If a cell holds several addresses, the first valid one is used."""
    if not email or not email.strip():
        return None
    for candidate in _MULTI_SPLIT.split(email.strip().lower()):
        candidate = candidate.strip("<>\"'()")
        if _EMAIL_RE.match(candidate):
            return candidate
    raise InvalidContact(f"invalid email: {email!r}")


def _normalise_one_phone(raw: str, country_code: str) -> str:
    if re.search(r"\d[.,]?\d*e\+?\d+", raw, re.IGNORECASE):
        raise InvalidContact(f"phone in Excel number format (format the column as text): {raw!r}")
    raw = re.sub(r"\.0+$", "", raw.strip())  # Excel exports 9876543210 as 9876543210.0
    digits = re.sub(r"\D", "", raw)
    if raw.startswith("+"):
        result = digits
    elif raw.startswith("00"):
        result = digits[2:]
    elif len(digits) == 10:
        result = country_code + digits
    elif len(digits) == 11 and digits.startswith("0"):
        result = country_code + digits[1:]
    elif len(digits) == 10 + len(country_code) and digits.startswith(country_code):
        result = digits
    else:
        raise InvalidContact(f"invalid phone: {raw!r}")
    if not 8 <= len(result) <= 15:
        raise InvalidContact(f"invalid phone: {raw!r}")
    return "+" + result


def normalise_phone(phone: str | None, country_code: str = "91") -> str | None:
    """Return the phone number in E.164 format (e.g. +919876543210).

    If a cell holds several numbers separated by '/', ',' or ';', the first valid one is used.
    """
    if not phone or not phone.strip():
        return None
    parts = [p for p in re.split(r"[;,/|]+", phone) if p.strip()]
    first_error: InvalidContact | None = None
    for part in parts:
        try:
            return _normalise_one_phone(part, country_code)
        except InvalidContact as exc:
            first_error = first_error or exc
    raise first_error or InvalidContact(f"invalid phone: {phone!r}")


def normalise_text(value: str | None) -> str | None:
    if not value or not value.strip():
        return None
    return re.sub(r"\s+", " ", value).strip()


def normalise_contact(contact: Contact, country_code: str = "91") -> Contact:
    """Return a cleaned copy of the contact, or raise InvalidContact.

    A bad email is tolerated if a valid phone exists (and vice versa).
    """
    errors: list[InvalidContact] = []
    email = phone = None
    try:
        email = normalise_email(contact.email)
    except InvalidContact as exc:
        errors.append(exc)
    try:
        phone = normalise_phone(contact.phone, country_code)
    except InvalidContact as exc:
        errors.append(exc)
    if not (email or phone):
        raise errors[0] if errors else InvalidContact("missing email and phone: an email or phone number is required")
    return contact.model_copy(
        update={"name": normalise_text(contact.name), "email": email, "phone": phone, "city": normalise_text(contact.city)}
    )


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def contact_keys(contact: Contact) -> list[str]:
    """Hashed identifiers for a normalised contact: email first (primary), then phone.

    Both are used for duplicate detection and caching, so the same person is not paid for twice
    when one row has their email and another only their phone.
    """
    return [_hash(v) for v in (contact.email, contact.phone) if v]


def contact_key(contact: Contact) -> str:
    """Primary, stable, non-reversible identifier used for file names."""
    keys = contact_keys(contact)
    if not keys:
        raise InvalidContact("missing email and phone: cannot build a key")
    return keys[0]
