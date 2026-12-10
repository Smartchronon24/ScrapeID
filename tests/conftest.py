import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from enrichment.config import EnrichmentSettings  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def _no_real_api_keys(monkeypatch):
    """Tests must never pick up a real key from the environment and call a live API."""
    import os

    for name in list(os.environ):
        if name.endswith("_API_KEY"):
            monkeypatch.delenv(name, raising=False)


@pytest.fixture
def settings(tmp_path: Path) -> EnrichmentSettings:
    """Isolated settings: never reads the real .env, writes only to tmp_path."""
    return EnrichmentSettings(
        _env_file=None,
        ENRICHMENT_PROVIDER="mock",
        PDL_API_KEY=None,
        APOLLO_API_KEY=None,
        ENRICHMENT_OUTPUT_DIR=tmp_path / "enriched",
        ENRICHMENT_STATE_DIR=tmp_path / "state",
        MONTHLY_CREDIT_CAP=100,
        MIN_CONFIDENCE=6,
    )
