"""Cleaning and validation of contact details before any provider call."""

import hashlib
import re

from .models import Contact

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$")


class InvalidContact(ValueError):
    """Raised when a contact cannot be used for enrichment."""


def normalise_email(email: str | None) -> str | None:
    if not email or not email.strip():
        return None
    value = email.strip().lower()
    if not _EMAIL_RE.match(value):
        raise InvalidContact(f"invalid email: {email!r}")
    return value


def normalise_phone(phone: str | None, country_code: str = "91") -> str | None:
    """Return the phone number in E.164 format (e.g. +919876543210)."""
    if not phone or not phone.strip():
        return None
    raw = phone.strip()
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
        raise InvalidContact(f"invalid phone: {phone!r}")
    if not 8 <= len(result) <= 15:
        raise InvalidContact(f"invalid phone: {phone!r}")
    return "+" + result


def normalise_text(value: str | None) -> str | None:
    if not value or not value.strip():
        return None
    return re.sub(r"\s+", " ", value).strip()


def normalise_contact(contact: Contact, country_code: str = "91") -> Contact:
    """Return a cleaned copy of the contact, or raise InvalidContact."""
    cleaned = contact.model_copy(
        update={
            "name": normalise_text(contact.name),
            "email": normalise_email(contact.email),
            "phone": normalise_phone(contact.phone, country_code),
            "city": normalise_text(contact.city),
        }
    )
    if not (cleaned.email or cleaned.phone):
        raise InvalidContact("an email or phone number is required")
    return cleaned


def contact_key(contact: Contact) -> str:
    """Stable, non-reversible identifier used for cache keys and file names."""
    basis = contact.email or contact.phone or ""
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()[:16]
