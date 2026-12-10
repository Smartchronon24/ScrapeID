"""The enrichment pipeline: normalise -> consent check -> safeguards -> provider -> minimise -> store."""

import logging
from collections.abc import Iterable

from pydantic import BaseModel, Field

from .config import EnrichmentSettings
from .models import Contact, EnrichmentRecord, EnrichmentResult, EnrichmentStatus
from .normalize import InvalidContact, contact_key, normalise_contact
from .providers.base import AuthError, EnrichmentProvider, ProviderError, QuotaExceeded
from .safeguards import CreditLedger, LookupCache
from .storage import AuditLog, JsonStore

logger = logging.getLogger(__name__)


class RunReport(BaseModel):
    total: int = 0
    invalid: int = 0
    no_consent: int = 0
    cached: int = 0
    matched: int = 0
    not_found: int = 0
    low_confidence: int = 0
    errors: int = 0
    skipped_cap: int = 0
    would_charge: int = 0
    credits_used: int = 0
    stopped_reason: str | None = None
    dry_run: bool = False
    records: list[EnrichmentRecord] = Field(default_factory=list, exclude=True)
    cached_records: list[EnrichmentRecord] = Field(default_factory=list, exclude=True)

    @property
    def lookups(self) -> int:
        return self.matched + self.not_found + self.low_confidence + self.errors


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
        self.cache = cache or LookupCache(state / "cache.json")
        self.ledger = ledger or CreditLedger(state / "credits.json", settings.MONTHLY_CREDIT_CAP)
        self.store = store or JsonStore(settings.ENRICHMENT_OUTPUT_DIR)
        self.audit = audit or AuditLog(state / "audit.jsonl")

    def run(self, contacts: Iterable[Contact], *, dry_run: bool = False) -> RunReport:
        report = RunReport(dry_run=dry_run)
        planned = 0  # lookups a dry run would make, to respect the cap in the estimate

        for raw in contacts:
            report.total += 1
            try:
                contact = normalise_contact(raw, self.settings.DEFAULT_COUNTRY_CODE)
            except InvalidContact as exc:
                report.invalid += 1
                self.audit.log("invalid", reason=str(exc).split(":")[0])
                continue

            key = contact_key(contact)
            if not contact.consent or contact.is_minor:
                report.no_consent += 1
                self.audit.log("skipped_no_consent", key=key, minor=contact.is_minor)
                continue
            if self.cache.has(key):
                report.cached += 1
                stored = self.store.load(key)
                if stored is not None:
                    report.cached_records.append(stored)
                self.audit.log("skipped_cached", key=key)
                continue
            if report.stopped_reason:
                report.skipped_cap += 1
                continue
            if self.ledger.used() + planned >= self.ledger.cap:
                report.stopped_reason = f"monthly credit cap reached ({self.ledger.cap})"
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
            self._record(key, contact, result, report)

        logger.info("run finished: %s", report.model_dump())
        return report

    def _enrich(self, contact: Contact, report: RunReport) -> EnrichmentResult | None:
        try:
            return self.provider.enrich(contact)
        except (AuthError, QuotaExceeded) as exc:
            report.stopped_reason = str(exc)
            self.audit.log("stopped", reason=str(exc))
            return None
        except ProviderError as exc:
            return EnrichmentResult(status=EnrichmentStatus.ERROR, error=str(exc))

    def _record(self, key: str, contact: Contact, result: EnrichmentResult, report: RunReport) -> None:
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
        counter = {
            EnrichmentStatus.MATCHED: "matched",
            EnrichmentStatus.NOT_FOUND: "not_found",
            EnrichmentStatus.LOW_CONFIDENCE: "low_confidence",
            EnrichmentStatus.ERROR: "errors",
        }[result.status]
        setattr(report, counter, getattr(report, counter) + 1)

        if result.status is not EnrichmentStatus.ERROR:  # errors are retried on the next run
            self.store.save(record)
            self.cache.put(key, result.status.value, self.provider.name)
        self.audit.log(
            "lookup",
            key=key,
            provider=self.provider.name,
            status=result.status.value,
            confidence=result.confidence,
            credits=result.credits_used,
            error=result.error,
        )
