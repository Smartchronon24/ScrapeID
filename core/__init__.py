"""Core data models and shared application types."""

from .matcher import CandidateMatch, EntityMatcher
from .models import (
    IdentityQuery,
    ProfileCandidate,
    ProfileResult,
    RawProfileData,
    SearchResult,
    TargetQuery,
)

__all__ = [
    "CandidateMatch",
    "EntityMatcher",
    "IdentityQuery",
    "ProfileCandidate",
    "ProfileResult",
    "RawProfileData",
    "SearchResult",
    "TargetQuery",
]
