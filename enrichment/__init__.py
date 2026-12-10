"""Consent-based contact enrichment pipeline.

Flow: input -> normalise -> consent check -> provider adapter -> minimise -> JSON + audit log.
The provider (mock, PDL or Apollo.io) is the only component that varies.
"""

from .config import EnrichmentSettings
from .models import Contact, EnrichedProfile, EnrichmentRecord, EnrichmentResult, EnrichmentStatus
from .pipeline import Pipeline, RunReport

__all__ = [
    "Contact",
    "EnrichedProfile",
    "EnrichmentRecord",
    "EnrichmentResult",
    "EnrichmentSettings",
    "EnrichmentStatus",
    "Pipeline",
    "RunReport",
]
