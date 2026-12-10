"""Local JSON persistence for selected profile scrape results."""

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


def save_profile_json(
    record: dict[str, Any],
    profile_url: str,
    output_dir: Path,
) -> Path:
    """Write a profile record to a timestamped JSON file and return its path."""
    profile_slug = urlparse(profile_url).path.strip("/").split("/")[-1]
    safe_slug = re.sub(r"[^A-Za-z0-9_-]+", "-", profile_slug).strip("-")
    if not safe_slug:
        safe_slug = "profile"
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / f"{safe_slug}_{timestamp}.json"
    output_path.write_text(
        json.dumps(record, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return output_path
