"""Confidence scoring for identity-query and profile-search result matches."""

import re

from pydantic import BaseModel, Field

from core.models import SearchResult, TargetQuery


class CandidateMatch(BaseModel):
    """A search result with an explainable identity-match confidence score."""

    profile_url: str
    title: str
    snippet: str
    confidence_score: float = Field(ge=0.0, le=1.0)
    match_reasons: list[str] = Field(default_factory=list)


class EntityMatcher:
    """Score and rank profile candidates against the supplied seed identity."""

    _NAME_WEIGHT = 0.55
    _COMPANY_WEIGHT = 0.20
    _CONTEXT_WEIGHT = 0.10
    _EMAIL_WEIGHT = 0.25

    def score_candidate(
        self, query: TargetQuery, result: SearchResult
    ) -> CandidateMatch:
        """Score one result using name, company/context, and email-domain signals."""
        title = result.title or result.display_name or ""
        snippet = result.snippet or ""
        searchable_text = self._normalize(f"{title} {snippet}")
        score = 0.0
        reasons: list[str] = []

        if query.name and self._contains_phrase(searchable_text, query.name):
            score += self._NAME_WEIGHT
            reasons.append("Exact name match")

        if query.company and self._contains_phrase(searchable_text, query.company):
            score += self._COMPANY_WEIGHT
            reasons.append(f"Company match: {query.company}")

        context_terms = [
            term
            for term in (query.role, query.keywords, query.location)
            if term and self._contains_phrase(searchable_text, term)
        ]
        if context_terms:
            score += self._CONTEXT_WEIGHT
            reasons.extend(f"Context match: {term}" for term in context_terms)

        if query.email:
            email = self._normalize(query.email)
            domain = email.rpartition("@")[2] if "@" in email else ""
            if email and self._contains_phrase(searchable_text, email):
                score += self._EMAIL_WEIGHT
                reasons.append("Email match")
            elif domain and self._contains_phrase(searchable_text, domain):
                score += self._EMAIL_WEIGHT
                reasons.append(f"Email domain match: {domain}")

        return CandidateMatch(
            profile_url=str(result.profile_url),
            title=title,
            snippet=snippet,
            confidence_score=min(score, 1.0),
            match_reasons=reasons,
        )

    def rank_candidates(
        self, query: TargetQuery, results: list[SearchResult]
    ) -> list[CandidateMatch]:
        """Score every result and order candidates by confidence."""
        candidates = [self.score_candidate(query, result) for result in results]
        return sorted(
            candidates, key=lambda candidate: candidate.confidence_score, reverse=True
        )

    @staticmethod
    def _normalize(value: str) -> str:
        return re.sub(r"\s+", " ", value.casefold()).strip()

    @classmethod
    def _contains_phrase(cls, text: str, phrase: str) -> bool:
        normalized_phrase = cls._normalize(phrase)
        if not normalized_phrase:
            return False
        pattern = rf"(?<!\w){re.escape(normalized_phrase)}(?!\w)"
        return re.search(pattern, text) is not None
