"""URL validation and normalization helpers for supported profile links."""

from urllib.parse import parse_qs, urlparse


def canonical_linkedin_profile_url(value: str) -> str | None:
    """Return a canonical LinkedIn profile URL, or None for non-profile links."""
    parsed = urlparse(value.strip())
    if parsed.path == "/url":
        query = parse_qs(parsed.query)
        redirect_target = (query.get("q") or query.get("url") or [None])[0]
        if redirect_target:
            parsed = urlparse(redirect_target)

    hostname = (parsed.hostname or "").casefold()
    if hostname != "linkedin.com" and not hostname.endswith(".linkedin.com"):
        return None

    path_parts = [part for part in parsed.path.split("/") if part]
    if len(path_parts) < 2 or path_parts[0].casefold() != "in":
        return None

    profile_path = "/in/" + path_parts[1]
    return f"https://www.linkedin.com{profile_path}"
