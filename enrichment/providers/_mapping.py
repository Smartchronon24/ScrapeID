"""Helpers for turning provider responses into EnrichedProfile values.

Provider APIs often return placeholders (booleans, nulls, nested objects) where a value is
missing or not included in the plan. These helpers keep only real values.
"""

from typing import Any


def clean_str(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def clean_str_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [v.strip() for v in value if isinstance(v, str) and v.strip()]


def as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def ensure_https(url: Any) -> str | None:
    text = clean_str(url)
    if text and not text.startswith(("http://", "https://")):
        text = "https://" + text
    return text
