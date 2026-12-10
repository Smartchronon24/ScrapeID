"""Edge cases likely to appear with real client lists and real provider APIs."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from conftest import load_fixture
from enrichment.cli import EXIT_STOPPED, EXIT_USAGE, main
from enrichment.config import EnrichmentSettings
from enrichment.ingest import CsvFormatError, read_csv
from enrichment.models import Contact, EnrichmentStatus
from enrichment.normalize import InvalidContact, contact_keys, normalise_contact, normalise_email, normalise_phone
from enrichment.pipeline import Pipeline
from enrichment.providers import ApolloProvider, MockProvider, PDLProvider, ProviderError
from enrichment.providers.apollo import score_match
from enrichment.safeguards import CreditLedger, LookupCache

ASHA = Contact(name="Asha Verma", email="asha.verma@example.com", city="Chennai", consent=True)


def mock_http(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


# ------------------------------------------------------------------ messy input values

@pytest.mark.parametrize(
    "raw, expected",
    [
        ("9876543210.0", "+919876543210"),          # Excel number exported as float
        ("9876543210 / 9123456789", "+919876543210"),  # two numbers in one cell
        ("abc / 9123456789", "+919123456789"),       # first one unusable, second fine
        ("+91-98765-43210", "+919876543210"),
    ],
)
def test_messy_phone_values(raw, expected):
    assert normalise_phone(raw) == expected


def test_excel_scientific_phone_is_rejected_with_a_helpful_reason():
    with pytest.raises(InvalidContact, match="Excel number format"):
        normalise_phone("9.87654E+09")


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("asha.verma@example.com; old@example.com", "asha.verma@example.com"),
        ("Asha Verma <Asha.Verma@Example.com>", "asha.verma@example.com"),
        ("not-an-email, asha.verma@example.com", "asha.verma@example.com"),
    ],
)
def test_messy_email_values(raw, expected):
    assert normalise_email(raw) == expected


def test_bad_email_is_tolerated_when_phone_is_valid():
    c = normalise_contact(Contact(email="broken@", phone="9800000001"))
    assert c.email is None and c.phone == "+919800000001"


# ------------------------------------------------------------------ CSV files from Excel / Sheets

def test_csv_header_variants_and_blank_lines(tmp_path: Path):
    path = tmp_path / "c.csv"
    path.write_text(
        "Full Name,E-mail,Mobile Number,Location,Marketing Consent,Age\n"
        "Asha Verma,asha.verma@example.com,9800000001,Chennai,Yes,17 years\n"
        ",,,,,\n",
        encoding="utf-8",
    )
    rows = read_csv(path)
    assert len(rows) == 1
    assert rows[0].email == "asha.verma@example.com" and rows[0].city == "Chennai"
    assert rows[0].consent is True and rows[0].is_minor is True


def test_csv_saved_by_excel_in_cp1252(tmp_path: Path):
    path = tmp_path / "c.csv"
    path.write_bytes("name,email,consent\nJosé Kumar,jose@example.com,yes\n".encode("cp1252"))
    assert read_csv(path)[0].name == "José Kumar"


def test_csv_without_consent_column_is_refused(tmp_path: Path):
    path = tmp_path / "c.csv"
    path.write_text("name,email\nAsha,asha.verma@example.com\n", encoding="utf-8")
    with pytest.raises(CsvFormatError, match="consent"):
        read_csv(path)


def test_csv_without_email_or_phone_column_is_refused(tmp_path: Path):
    path = tmp_path / "c.csv"
    path.write_text("name,city,consent\nAsha,Chennai,yes\n", encoding="utf-8")
    with pytest.raises(CsvFormatError, match="email"):
        read_csv(path)


def test_unknown_consent_values_mean_no(tmp_path: Path):
    path = tmp_path / "c.csv"
    path.write_text("email,consent\na@example.com,maybe\nb@example.com,\nc@example.com,Y\n", encoding="utf-8")
    assert [r.consent for r in read_csv(path)] == [False, False, True]


# ------------------------------------------------------------------ duplicates and caching

def test_same_person_twice_in_one_file_is_looked_up_once(settings):
    provider = MockProvider()
    dupes = [ASHA, ASHA.model_copy(update={"email": "ASHA.VERMA@example.com "})]
    report = Pipeline(provider, settings).run(dupes)
    assert provider.calls == 1 and report.duplicates == 1
    dry = Pipeline(MockProvider(), settings.model_copy(update={"ENRICHMENT_STATE_DIR": settings.ENRICHMENT_STATE_DIR / "x"})).run(dupes, dry_run=True)
    assert dry.would_charge == 1


def test_same_person_by_email_then_by_phone_is_not_paid_twice(settings):
    provider = MockProvider()
    with_both = Contact(email="asha.verma@example.com", phone="9800000001", consent=True)
    phone_only = Contact(phone="+91 98000 00001", consent=True)
    Pipeline(provider, settings).run([with_both])
    second = Pipeline(provider, settings).run([phone_only])
    assert second.cached == 1 and provider.calls == 1
    assert len(contact_keys(normalise_contact(with_both))) == 2


def test_mock_results_do_not_block_real_provider_lookups(settings):
    Pipeline(MockProvider(), settings).run([ASHA])
    pdl = PDLProvider("k", client=mock_http(lambda r: httpx.Response(200, json=load_fixture("pdl_match.json"))))
    report = Pipeline(pdl, settings).run([ASHA])
    assert report.cached == 0 and report.matched == 1
    out = settings.ENRICHMENT_OUTPUT_DIR
    assert len(list((out / "mock").glob("*.json"))) == 1 and len(list((out / "pdl").glob("*.json"))) == 1


def test_mock_credits_do_not_count_against_real_cap(settings, tmp_path):
    path = tmp_path / "credits.json"
    CreditLedger(path, cap=1, provider="mock").add(1)
    assert CreditLedger(path, cap=1, provider="pdl").can_spend()


def test_not_found_is_retried_after_retry_period(tmp_path):
    now = {"t": datetime(2026, 1, 1, tzinfo=timezone.utc)}
    path = tmp_path / "cache.json"
    LookupCache(path, "pdl", retry_days=90, now=lambda: now["t"]).put(["k1"], "not_found", "k1")
    LookupCache(path, "pdl", now=lambda: now["t"]).put(["k2"], "matched", "k2")
    now["t"] += timedelta(days=91)
    later = LookupCache(path, "pdl", retry_days=90, now=lambda: now["t"])
    assert not later.has("k1")  # may exist in the provider's data now
    assert later.has("k2")      # matches are kept


def test_corrupted_state_file_gives_clear_cli_error(settings, capsys):
    settings.ENRICHMENT_STATE_DIR.mkdir(parents=True)
    (settings.ENRICHMENT_STATE_DIR / "cache.json").write_text("{not json", encoding="utf-8")
    assert main(["--email", "asha.verma@example.com", "--consent"], settings=settings) == EXIT_USAGE
    assert "corrupted" in capsys.readouterr().err


# ------------------------------------------------------------------ provider responses

def test_rejected_request_is_not_charged_or_retried(settings):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(400, json={"error": {"type": "invalid_request_error"}})

    pdl = PDLProvider("k", client=mock_http(handler))
    first = Pipeline(pdl, settings).run([ASHA])
    second = Pipeline(pdl, settings).run([ASHA])
    assert first.invalid_request == 1 and first.credits_used == 0
    assert second.cached == 1 and calls["n"] == 1


def test_retry_after_header_is_respected():
    waits = []
    responses = iter([httpx.Response(429, headers={"Retry-After": "7"}), httpx.Response(200, json=load_fixture("pdl_match.json"))])
    pdl = PDLProvider("k", client=mock_http(lambda r: next(responses)), sleep=waits.append)
    assert pdl.enrich(ASHA).status is EnrichmentStatus.MATCHED
    assert waits == [7.0]


def test_invalid_json_from_provider_is_an_error_not_a_crash():
    pdl = PDLProvider("k", client=mock_http(lambda r: httpx.Response(200, text="<html>gateway</html>")))
    with pytest.raises(ProviderError, match="JSON"):
        pdl.enrich(ASHA)


def test_unexpected_bug_in_one_contact_does_not_stop_the_run(settings):
    class Flaky(MockProvider):
        def enrich(self, contact):
            if contact.email == "asha.verma@example.com":
                raise KeyError("job_title")
            return super().enrich(contact)

    rahul = Contact(email="rahul.mehta@example.com", consent=True)
    report = Pipeline(Flaky(), settings).run([ASHA, rahul])
    assert report.errors == 1 and report.matched == 1
    audit = (settings.ENRICHMENT_STATE_DIR / "audit.jsonl").read_text(encoding="utf-8")
    assert "unexpected: KeyError" in audit


def test_auth_failure_exits_with_stopped_code(settings, capsys, monkeypatch):
    import enrichment.cli as cli

    failing = PDLProvider("bad", client=mock_http(lambda r: httpx.Response(401)))
    monkeypatch.setattr(cli, "get_provider", lambda s: failing)
    assert main(["--email", "asha.verma@example.com", "--consent"], settings=settings) == EXIT_STOPPED
    captured = capsys.readouterr()
    assert "authentication failed" in captured.out + captured.err


def test_apollo_phone_only_contact_is_skipped_without_a_call(settings):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(200, json=load_fixture("apollo_match.json"))

    report = Pipeline(ApolloProvider("ak", client=mock_http(handler)), settings).run(
        [Contact(phone="9800000003", consent=True)]
    )
    assert calls["n"] == 0 and report.invalid_request == 1 and report.credits_used == 0


@pytest.mark.parametrize(
    "input_name, input_city, expected_min",
    [
        ("R. Mehta", "Bangalore", 9),        # initial + old city name still agree
        ("Rahul Mehta", "Bengaluru", 10),
        ("Someone Else", "Mumbai", 0),
    ],
)
def test_apollo_scoring_handles_initials_and_city_aliases(input_name, input_city, expected_min):
    person = load_fixture("apollo_match.json")["person"]
    score = score_match(Contact(name=input_name, email="x@example.com", city=input_city), person)
    if expected_min == 0:
        assert score < 6
    else:
        assert score >= expected_min


def test_pdl_boolean_skills_and_education_entries_are_ignored():
    body = load_fixture("pdl_match.json")
    body["data"]["skills"] = True
    body["data"]["education"] = [True, {"school": None}]
    pdl = PDLProvider("k", client=mock_http(lambda r: httpx.Response(200, json=body)))
    profile = pdl.enrich(ASHA).profile
    assert profile.skills == [] and profile.education == []


# ------------------------------------------------------------------ settings from .env

def test_keep_fields_accepts_comma_separated_and_rejects_typos(monkeypatch):
    monkeypatch.setenv("KEEP_FIELDS", "job_title, skills")
    monkeypatch.setenv("ENRICHMENT_PROVIDER", "PDL")
    s = EnrichmentSettings(_env_file=None)
    assert s.KEEP_FIELDS == ["job_title", "skills"] and s.ENRICHMENT_PROVIDER.value == "pdl"
    monkeypatch.setenv("KEEP_FIELDS", "job_title,skils")
    with pytest.raises(ValidationError, match="skils"):
        EnrichmentSettings(_env_file=None)


def test_non_ascii_names_survive_round_trip(settings):
    tamil = Contact(name="அஷா வர்மா", email="asha.verma@example.com", consent=True)
    report = Pipeline(MockProvider(), settings).run([tamil])
    saved = json.loads(next((settings.ENRICHMENT_OUTPUT_DIR / "mock").glob("*.json")).read_text(encoding="utf-8"))
    assert saved["input"]["name"] == "அஷா வர்மா" and report.matched == 1
