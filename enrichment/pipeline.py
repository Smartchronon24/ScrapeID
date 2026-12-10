"""The enrichment pipeline: normalise -> dedupe -> consent check -> safeguards -> provider -> minimise -> store."""

import logging
from collections.abc import Iterable
from typing import Literal

from pydantic import BaseModel, Field

from .config import EnrichmentSettings
from .models import Contact, EnrichmentRecord, EnrichmentResult, EnrichmentStatus
from .normalize import InvalidContact, contact_keys, normalise_contact
from .providers.base import AuthError, EnrichmentProvider, ProviderError, QuotaExceeded
from .safeguards import CreditLedger, LookupCache
from .storage import AuditLog, JsonStore

logger = logging.getLogger(__name__)

_COUNTERS = {
    EnrichmentStatus.MATCHED: "matched",
    EnrichmentStatus.NOT_FOUND: "not_found",
    EnrichmentStatus.LOW_CONFIDENCE: "low_confidence",
    EnrichmentStatus.INCOMPLETE: "incomplete",
    EnrichmentStatus.INVALID_REQUEST: "invalid_request",
    EnrichmentStatus.ERROR: "errors",
}


class RunReport(BaseModel):
    total: int = 0
    invalid: int = 0
    duplicates: int = 0
    no_consent: int = 0
    cached: int = 0
    matched: int = 0
    not_found: int = 0
    low_confidence: int = 0
    incomplete: int = 0
    reused: int = 0
    invalid_request: int = 0
    errors: int = 0
    skipped_cap: int = 0
    would_charge: int = 0
    credits_used: int = 0
    stopped_reason: str | None = None
    stop_kind: Literal["cap", "account"] | None = None
    dry_run: bool = False
    records: list[EnrichmentRecord] = Field(default_factory=list, exclude=True)
    cached_records: list[EnrichmentRecord] = Field(default_factory=list, exclude=True)

    @property
    def lookups(self) -> int:
        """Contacts actually sent to the provider (rejected-before-sending ones are not counted)."""
        return self.matched + self.not_found + self.low_confidence + self.incomplete + self.errors


class Pipeline:
    def __init__(
        self,
        provider: EnrichmentProvider,
        settings: EnrichmentSettings,
        *,
        cache: LookupCache | None = None,
        ledger: CreditLedger | None = None,
        store: JsonStore | None = None,
        audit: AuditLog | None = None,
    ) -> None:
        state = settings.ENRICHMENT_STATE_DIR
        self.provider = provider
        self.settings = settings
        self.cache = cache or LookupCache(
            state / "cache.json", provider.name, retry_days=settings.NOT_FOUND_RETRY_DAYS
        )
        self.ledger = ledger or CreditLedger(state / "credits.json", settings.MONTHLY_CREDIT_CAP, provider.name)
        self.store = store or JsonStore(settings.ENRICHMENT_OUTPUT_DIR)
        self.audit = audit or AuditLog(state / "audit.jsonl")

    def run(self, contacts: Iterable[Contact], *, dry_run: bool = False) -> RunReport:
        report = RunReport(dry_run=dry_run)
        planned = 0  # lookups a dry run would make, to respect the cap in the estimate
        seen: set[str] = set()  # keys already handled in this run (same person twice in one file)

        for raw in contacts:
            report.total += 1
            try:
                contact = normalise_contact(raw, self.settings.DEFAULT_COUNTRY_CODE)
            except InvalidContact as exc:
                report.invalid += 1
                self.audit.log("invalid", reason=str(exc).split(":")[0])
                continue

            keys = contact_keys(contact)
            key = keys[0]
            if seen.intersection(keys):
                report.duplicates += 1
                self.audit.log("skipped_duplicate", key=key)
                continue
            seen.update(keys)

            if not contact.consent or contact.is_minor:
                report.no_consent += 1
                self.audit.log("skipped_no_consent", key=key, minor=contact.is_minor or None)
                continue

            cached = self.cache.lookup(keys)
            if cached is not None:
                report.cached += 1
                stored = self.store.load(self.provider.name, cached["id"])
                if stored is not None:
                    report.cached_records.append(stored)
                self.audit.log("skipped_cached", key=key, provider=self.provider.name)
                continue

            if self.settings.REUSE_MATCHES_FROM_OTHER_PROVIDERS:
                other = self.cache.lookup_match_from_other_provider(keys)
                if other is not None:
                    other_provider, entry = other
                    report.reused += 1
                    stored = self.store.load(other_provider, entry["id"])
                    if stored is not None:
                        report.cached_records.append(stored)
                    self.audit.log("skipped_matched_by_other_provider", key=key, provider=other_provider)
                    continue

            if report.stopped_reason:
                report.skipped_cap += 1
                continue
            if self.ledger.used() + planned >= self.ledger.cap:
                report.stopped_reason = f"monthly credit cap reached ({self.ledger.cap} for {self.provider.name})"
                report.stop_kind = "cap"
                report.skipped_cap += 1
                self.audit.log("stopped", reason=report.stopped_reason)
                continue
            if dry_run:
                planned += 1
                report.would_charge += 1
                continue

            result = self._enrich(contact, report)
            if result is None:  # run stopped by an account-level error
                report.skipped_cap += 1
                continue
            self._record(keys, contact, self._apply_quality_rules(result), report)

        logger.info("run finished: %s", report.model_dump())
        return report

    def _enrich(self, contact: Contact, report: RunReport) -> EnrichmentResult | None:
        try:
            return self.provider.enrich(contact)
        except (AuthError, QuotaExceeded) as exc:
            report.stopped_reason = str(exc)
            report.stop_kind = "account"
            self.audit.log("stopped", reason=str(exc))
            return None
        except ProviderError as exc:
            return EnrichmentResult(status=EnrichmentStatus.ERROR, error=str(exc))
        except Exception as exc:  # a bug or unexpected response must not abort the whole run
            logger.exception("unexpected error from provider %s", self.provider.name)
            return EnrichmentResult(status=EnrichmentStatus.ERROR, error=f"unexpected: {type(exc).__name__}: {exc}")

    def _apply_quality_rules(self, result: EnrichmentResult) -> EnrichmentResult:
        """Apply MIN_CONFIDENCE and REQUIRED_FIELDS the same way for every provider."""
        if result.status is not EnrichmentStatus.MATCHED:
            return result
        if result.confidence is not None and result.confidence < self.settings.MIN_CONFIDENCE:
            return result.model_copy(update={"status": EnrichmentStatus.LOW_CONFIDENCE, "profile": None})
        profile = result.profile
        missing = [f for f in self.settings.REQUIRED_FIELDS if not profile or not getattr(profile, f)]
        if missing:
            return result.model_copy(
                update={"status": EnrichmentStatus.INCOMPLETE, "profile": None,
                        "error": f"missing required fields: {', '.join(missing)}"}
            )
        return result

    def _record(self, keys: list[str], contact: Contact, result: EnrichmentResult, report: RunReport) -> None:
        key = keys[0]
        self.ledger.add(result.credits_used)
        report.credits_used += result.credits_used
        data = {}
        if result.status is EnrichmentStatus.MATCHED and result.profile:
            data = result.profile.minimise(self.settings.KEEP_FIELDS)
        record = EnrichmentRecord(
            id=key,
            input=contact,
            provider=self.provider.name,
            status=result.status,
            confidence=result.confidence,
            data=data,
            credits_used=result.credits_used,
            error=result.error,
            raw=result.raw if self.settings.KEEP_RAW else None,
        )
        report.records.append(record)
        counter = _COUNTERS[result.status]
        setattr(report, counter, getattr(report, counter) + 1)

        if result.status is not EnrichmentStatus.ERROR:  # errors are retried on the next run
            self.store.save(record)
            self.cache.put(keys, result.status.value, key)
        self.audit.log(
            "lookup",
            key=key,
            provider=self.provider.name,
            status=result.status.value,
            confidence=result.confidence,
            credits=result.credits_used,
            error=": ".join(result.error.split(": ")[:2]) if result.error else None,  # no response text
        )
