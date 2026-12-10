"""Provider contract tests.

Every HTTP provider must behave the same way towards the pipeline. Adding a provider means
adding one ProviderCase below with simulated responses; the same checks then run against it.
These tests also prove that switching providers needs no change outside enrichment/providers/.
"""

import importlib
from collections.abc import Callable
from dataclasses import dataclass

import httpx
import pytest

from conftest import load_fixture
from enrichment.models import Contact, EnrichedProfile, EnrichmentResult, EnrichmentStatus
from enrichment.pipeline import Pipeline
from enrichment.providers import (
    AuthError,
    EnrichmentProvider,
    MockProvider,
    ProviderError,
    ProviderSpec,
    QuotaExceeded,
    available,
    get_provider,
    register,
    unregister,
)

CONTACT = Contact(name="Asha Verma", email="asha.verma@example.com", phone="+919800000001", city="Chennai", consent=True)


@dataclass
class ProviderCase:
    name: str
    make: Callable[[httpx.Client], EnrichmentProvider]
    match: Callable[[], httpx.Response]
    not_found: Callable[[], httpx.Response]


def no_sleep(_s: float) -> None:
    pass


def _pdl(client):
    from enrichment.providers import PDLProvider

    return PDLProvider("k", client=client, sleep=no_sleep, max_retries=1)


def _apollo(client):
    from enrichment.providers import ApolloProvider

    return ApolloProvider("k", client=client, sleep=no_sleep, max_retries=1)


CASES = [
    ProviderCase(
        "pdl",
        _pdl,
        match=lambda: httpx.Response(200, json=load_fixture("pdl_match.json")),
        not_found=lambda: httpx.Response(404, json=load_fixture("pdl_not_found.json")),
    ),
    ProviderCase(
        "apollo",
        _apollo,
        match=lambda: httpx.Response(200, json=load_fixture("apollo_match.json")),
        not_found=lambda: httpx.Response(200, json={"person": None}),
    ),
]
IDS = [c.name for c in CASES]


def run(case: ProviderCase, *responses: Callable[[], httpx.Response] | httpx.Response) -> EnrichmentResult:
    queue = list(responses)

    def handler(_request):
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        return item() if callable(item) else item

    return case.make(httpx.Client(transport=httpx.MockTransport(handler))).enrich(CONTACT)


# ------------------------------------------------------------------ contract every adapter must meet

@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_match_returns_common_profile_and_valid_confidence(case):
    result = run(case, case.match)
    assert result.status is EnrichmentStatus.MATCHED
    assert isinstance(result.profile, EnrichedProfile) and result.profile.job_title
    assert result.confidence is None or 0 <= result.confidence <= 10
    assert result.credits_used >= 1


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_not_found_is_free(case):
    result = run(case, case.not_found)
    assert result.status is EnrichmentStatus.NOT_FOUND and result.credits_used == 0 and result.profile is None


@pytest.mark.parametrize("case", CASES, ids=IDS)
@pytest.mark.parametrize("status, error", [(401, AuthError), (403, AuthError), (402, QuotaExceeded)])
def test_account_errors(case, status, error):
    with pytest.raises(error):
        run(case, httpx.Response(status))


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_rejected_input_is_free_and_final(case):
    result = run(case, httpx.Response(422, json={"error": "bad input"}))
    assert result.status is EnrichmentStatus.INVALID_REQUEST and result.credits_used == 0


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_rate_limit_is_retried(case):
    assert run(case, httpx.Response(429), case.match).status is EnrichmentStatus.MATCHED


@pytest.mark.parametrize("case", CASES, ids=IDS)
@pytest.mark.parametrize("response", [httpx.Response(503), httpx.Response(200, text="<html>")], ids=["5xx", "not-json"])
def test_temporary_failures_raise_provider_error(case, response):
    with pytest.raises(ProviderError):
        run(case, response)


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_missing_key_is_an_auth_error(case, settings):
    with pytest.raises(AuthError):
        get_provider(settings.model_copy(update={"ENRICHMENT_PROVIDER": case.name}))


def test_every_registered_provider_is_covered_here():
    http_providers = {name for name, spec in available().items() if spec.requires_api_key}
    assert http_providers <= set(IDS), "add a ProviderCase for each new provider"


@pytest.mark.parametrize("name", sorted(available()))
def test_registered_specs_build_from_settings(name, settings, monkeypatch):
    monkeypatch.setenv(f"{name.upper()}_API_KEY", "k")
    provider = get_provider(settings.model_copy(update={"ENRICHMENT_PROVIDER": name}))
    assert provider.name == name


def test_template_is_a_working_adapter(settings, monkeypatch):
    """The copy-me template must stay valid; it is not auto-registered (leading underscore)."""
    assert "example" not in available()
    template = importlib.import_module("enrichment.providers._template")
    monkeypatch.setenv("EXAMPLE_API_KEY", "k")
    client = httpx.Client(transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json={"person": {"title": "Analyst", "company": {"name": "Co"}}})))
    provider = template.PROVIDER_SPEC.build(settings, client)
    result = provider.enrich(CONTACT)
    assert result.status is EnrichmentStatus.MATCHED and result.profile.company == "Co"


# ------------------------------------------------------------------ switching and adding providers

def test_quality_rules_are_the_same_for_every_provider(settings):
    """A weak or incomplete match is handled by the pipeline, not by each adapter."""

    class Fixed(EnrichmentProvider):
        name = "fixed"

        def __init__(self, result):
            self.result = result

        def enrich(self, contact):
            return self.result

    weak = EnrichmentResult(status=EnrichmentStatus.MATCHED, confidence=2, profile=EnrichedProfile(job_title="X"), credits_used=1)
    no_title = EnrichmentResult(status=EnrichmentStatus.MATCHED, confidence=9, profile=EnrichedProfile(company="Y"), credits_used=1)
    assert Pipeline(Fixed(weak), settings).run([CONTACT]).low_confidence == 1
    other = settings.model_copy(update={"ENRICHMENT_STATE_DIR": settings.ENRICHMENT_STATE_DIR / "2"})
    report = Pipeline(Fixed(no_title), other).run([CONTACT])
    assert report.incomplete == 1 and "job_title" in report.records[0].error


def test_new_provider_plugs_in_without_core_changes(settings, monkeypatch):
    """Register a brand-new provider at runtime and run it through the normal entry points."""

    class Acme(EnrichmentProvider):
        name = "acme"

        def __init__(self, key):
            self.key = key

        def enrich(self, contact):
            return EnrichmentResult(
                status=EnrichmentStatus.MATCHED, confidence=9, credits_used=1,
                profile=EnrichedProfile(job_title="Teacher", company="Acme School"),
            )

    spec = ProviderSpec(name="acme", build=lambda s, c: Acme(s.api_key_for("acme")), summary="test")
    register(spec)
    try:
        monkeypatch.setenv("ACME_API_KEY", "secret")  # generic <NAME>_API_KEY convention
        cfg = settings.model_copy(update={"ENRICHMENT_PROVIDER": "ACME".lower()})
        provider = get_provider(cfg)
        assert provider.key == "secret"
        report = Pipeline(provider, cfg).run([CONTACT])
        assert report.matched == 1
        assert (settings.ENRICHMENT_OUTPUT_DIR / "acme").is_dir()
    finally:
        unregister("acme")


def test_migrating_provider_can_reuse_existing_matches(settings):
    """Switching provider: by default everyone is looked up again; with reuse, matched people are not."""
    Pipeline(MockProvider(), settings).run([CONTACT])

    calls = {"n": 0}

    def handler(_r):
        calls["n"] += 1
        return httpx.Response(200, json=load_fixture("pdl_match.json"))

    def pdl():
        from enrichment.providers import PDLProvider

        return PDLProvider("k", client=httpx.Client(transport=httpx.MockTransport(handler)))

    reuse = settings.model_copy(update={"REUSE_MATCHES_FROM_OTHER_PROVIDERS": True})
    report = Pipeline(pdl(), reuse).run([CONTACT])
    assert report.reused == 1 and calls["n"] == 0
    assert report.cached_records[0].provider == "mock"

    fresh = Pipeline(pdl(), settings).run([CONTACT])
    assert fresh.matched == 1 and calls["n"] == 1


def test_records_have_same_shape_for_every_provider(settings):
    from enrichment.models import EnrichmentRecord

    Pipeline(MockProvider(), settings).run([CONTACT])
    pdl_mod = importlib.import_module("enrichment.providers.pdl")
    pdl = pdl_mod.PDLProvider("k", client=httpx.Client(transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json=load_fixture("pdl_match.json")))))
    Pipeline(pdl, settings).run([CONTACT])
    files = sorted(settings.ENRICHMENT_OUTPUT_DIR.glob("*/*.json"))
    records = [EnrichmentRecord.model_validate_json(f.read_text(encoding="utf-8")) for f in files]
    assert {r.provider for r in records} == {"mock", "pdl"}
    assert all(r.schema_version == 1 and set(r.data) <= set(EnrichedProfile.model_fields) for r in records)


def test_core_code_does_not_depend_on_any_specific_provider():
    """Only enrichment/providers/ may know provider names, URLs or response formats."""
    import re
    from pathlib import Path

    core = Path(__file__).resolve().parent.parent / "enrichment"
    names = [n for n in available() if n != "mock"]
    offenders = []
    for path in core.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        text = text.replace('"PDL_REQUIRED_FIELDS"', "")  # backwards-compatible alias only
        for name in names:
            if re.search(rf"\b{name}\b", text, re.IGNORECASE):
                offenders.append(f"{path.name}: {name}")
    assert not offenders, offenders
