import json
from datetime import datetime, timezone

import httpx

from conftest import load_fixture
from enrichment.models import Contact, EnrichmentStatus
from enrichment.pipeline import Pipeline
from enrichment.providers import MockProvider, PDLProvider
from enrichment.report import build_pilot_report
from enrichment.safeguards import CreditLedger, LookupCache

ASHA = Contact(name="Asha Verma", email="asha.verma@example.com", city="Chennai", consent=True)
RAHUL = Contact(name="Rahul Mehta", email="rahul.mehta@example.com", consent=True)
PRIYA = Contact(name="Priya Nair", phone="98000 00003", consent=True)
UNKNOWN = Contact(name="Not In Fixtures", email="unknown@example.com", consent=True)


def audit_events(settings):
    path = settings.ENRICHMENT_STATE_DIR / "audit.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_end_to_end_writes_minimised_json(settings):
    report = Pipeline(MockProvider(), settings).run([ASHA, UNKNOWN])

    assert (report.matched, report.not_found, report.credits_used) == (1, 1, 1)
    files = sorted((settings.ENRICHMENT_OUTPUT_DIR / "mock").glob("*.json"))
    assert len(files) == 2
    record = json.loads(next(f for f in files if "matched" in f.read_text()).read_text())
    assert record["data"]["job_title"] == "Data Analyst"
    assert record["input"]["email"] == "asha.verma@example.com"
    assert "internal_notes" not in json.dumps(record)  # not in KEEP_FIELDS
    assert "raw" not in record  # KEEP_RAW is off by default


def test_skips_invalid_no_consent_and_minors(settings):
    provider = MockProvider()
    contacts = [
        Contact(name="No Contact Details"),
        Contact(email="asha.verma@example.com", consent=False),
        Contact(email="rahul.mehta@example.com", consent=True, is_minor=True),
    ]
    report = Pipeline(provider, settings).run(contacts)
    assert (report.invalid, report.no_consent, report.lookups) == (1, 2, 0)
    assert provider.calls == 0
    events = [e["event"] for e in audit_events(settings)]
    assert events == ["invalid", "skipped_no_consent", "skipped_no_consent"]
    assert "asha" not in json.dumps(audit_events(settings))  # audit log holds no contact details


def test_cache_prevents_paying_twice(settings):
    provider = MockProvider()
    Pipeline(provider, settings).run([ASHA, UNKNOWN])
    second = Pipeline(provider, settings).run([ASHA, UNKNOWN])
    assert second.cached == 2 and second.lookups == 0 and provider.calls == 2


def test_phone_only_contact_is_normalised_and_matched(settings):
    report = Pipeline(MockProvider(), settings).run([PRIYA])
    assert report.matched == 1
    assert report.records[0].input.phone == "+919800000003"


def test_credit_cap_stops_the_run(settings):
    capped = settings.model_copy(update={"MONTHLY_CREDIT_CAP": 1})
    report = Pipeline(MockProvider(), capped).run([ASHA, RAHUL, PRIYA])
    assert report.matched == 1 and report.skipped_cap == 2
    assert "cap" in report.stopped_reason


def test_credit_cap_is_per_month(settings, tmp_path):
    month = {"now": datetime(2026, 12, 15, tzinfo=timezone.utc)}
    ledger = CreditLedger(tmp_path / "credits.json", cap=1, provider="pdl", now=lambda: month["now"])
    ledger.add(1)
    assert not ledger.can_spend()
    month["now"] = datetime(2027, 1, 2, tzinfo=timezone.utc)
    assert ledger.can_spend() and ledger.remaining() == 1


def test_dry_run_calls_nothing_and_writes_nothing(settings):
    provider = MockProvider()
    report = Pipeline(provider, settings).run([ASHA, RAHUL, UNKNOWN], dry_run=True)
    assert report.would_charge == 3 and provider.calls == 0
    assert not settings.ENRICHMENT_OUTPUT_DIR.exists()


def test_keep_raw_stores_full_response(settings):
    raw_settings = settings.model_copy(update={"KEEP_RAW": True})
    report = Pipeline(MockProvider(), raw_settings).run([ASHA])
    assert report.records[0].raw["internal_notes"]


def test_provider_errors_are_not_cached_so_they_retry(settings):
    flaky = PDLProvider("k", client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500))),
                        max_retries=0)
    report = Pipeline(flaky, settings).run([ASHA])
    assert report.errors == 1 and report.credits_used == 0
    assert not LookupCache(settings.ENRICHMENT_STATE_DIR / "cache.json", "pdl").has(report.records[0].id)


def test_quota_error_stops_remaining_contacts(settings):
    broke = PDLProvider("k", client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(402))))
    report = Pipeline(broke, settings).run([ASHA, RAHUL])
    assert report.lookups == 0 and report.skipped_cap == 2
    assert "credits" in report.stopped_reason


def test_pipeline_with_simulated_pdl(settings):
    def handler(request):
        if request.url.params.get("email") == "asha.verma@example.com":
            return httpx.Response(200, json=load_fixture("pdl_match.json"))
        return httpx.Response(404, json=load_fixture("pdl_not_found.json"))

    pdl = PDLProvider("k", client=httpx.Client(transport=httpx.MockTransport(handler)))
    report = Pipeline(pdl, settings).run([ASHA, UNKNOWN])
    assert (report.matched, report.not_found, report.credits_used) == (1, 1, 1)
    matched = next(r for r in report.records if r.status is EnrichmentStatus.MATCHED)
    assert matched.provider == "pdl" and matched.data["skills"] == ["sql", "python", "power bi"]
    assert "interests" not in matched.data and "birth_year" not in matched.model_dump_json()


def test_pilot_report(settings):
    report = Pipeline(MockProvider(), settings).run([ASHA, RAHUL, PRIYA, UNKNOWN])
    summary = build_pilot_report(report, settings.KEEP_FIELDS, monthly_fee=100)
    assert summary["lookups"] == 4 and summary["match_rate"] == 0.75
    assert summary["useful_matches"] == 3
    assert summary["cost_per_useful_record"] == round(100 / 3, 2)
    assert summary["field_coverage"]["job_title"] == 1.0
    assert summary["field_coverage"]["linkedin_url"] == 0.67
