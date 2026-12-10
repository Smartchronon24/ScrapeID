"""Mock-integration tests: real adapter code against simulated PDL / Apollo HTTP responses."""

import httpx
import pytest

from conftest import load_fixture
from enrichment.models import Contact, EnrichmentStatus
from enrichment.providers import (
    ApolloProvider,
    AuthError,
    MockProvider,
    PDLProvider,
    ProviderError,
    QuotaExceeded,
    get_provider,
)

ASHA = Contact(name="Asha Verma", email="asha.verma@example.com", phone="+919800000001", city="Chennai", consent=True)
RAHUL = Contact(name="Rahul Mehta", email="rahul.mehta@example.com", city="Bengaluru", consent=True)


def client_with(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def no_sleep(_seconds: float) -> None:
    pass


# ---------------------------------------------------------------- mock provider

def test_mock_provider_match_not_found_and_weak():
    p = MockProvider(min_confidence=6)
    assert p.enrich(ASHA).status is EnrichmentStatus.MATCHED
    assert p.enrich(Contact(email="nobody@example.com")).status is EnrichmentStatus.NOT_FOUND
    weak = p.enrich(Contact(email="weak.match@example.com"))
    assert weak.status is EnrichmentStatus.NOT_FOUND and weak.credits_used == 0


def test_mock_provider_matches_on_phone():
    result = MockProvider().enrich(Contact(phone="+919800000003"))
    assert result.profile.job_title == "Marketing Executive"


# ---------------------------------------------------------------- PDL

def test_pdl_match_maps_fields_and_sends_safeguard_params():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["params"] = dict(request.url.params)
        seen["key"] = request.headers.get("X-Api-Key")
        return httpx.Response(200, json=load_fixture("pdl_match.json"))

    p = PDLProvider("test-key", min_confidence=7, required="job_title", client=client_with(handler))
    result = p.enrich(ASHA)

    assert seen["url"].startswith("https://api.peopledatalabs.com/v5/person/enrich")
    assert seen["key"] == "test-key"
    assert seen["params"]["min_likelihood"] == "7"
    assert seen["params"]["required"] == "job_title"
    assert seen["params"]["email"] == "asha.verma@example.com"
    assert seen["params"]["phone"] == "+919800000001"
    assert seen["params"]["locality"] == "Chennai"
    assert seen["params"]["country"] == "india"

    assert result.status is EnrichmentStatus.MATCHED
    assert result.confidence == 8 and result.credits_used == 1
    prof = result.profile
    assert prof.job_title == "data analyst"
    assert prof.company == "example analytics pvt ltd"
    assert prof.skills == ["sql", "python", "power bi"]
    assert prof.education == ["example institute of technology (bachelors, computer science)"]
    assert prof.linkedin_url == "https://linkedin.com/in/asha-verma-example"
    assert prof.location == "chennai, tamil nadu, india"


def test_pdl_not_found_costs_nothing():
    p = PDLProvider("k", client=client_with(lambda r: httpx.Response(404, json=load_fixture("pdl_not_found.json"))))
    result = p.enrich(ASHA)
    assert result.status is EnrichmentStatus.NOT_FOUND and result.credits_used == 0


@pytest.mark.parametrize("status, error", [(401, AuthError), (403, AuthError), (402, QuotaExceeded)])
def test_pdl_account_errors_stop_the_run(status, error):
    p = PDLProvider("k", client=client_with(lambda r: httpx.Response(status, json={"status": status})))
    with pytest.raises(error):
        p.enrich(ASHA)


def test_pdl_retries_on_rate_limit_then_succeeds():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] < 3:
            return httpx.Response(429, json={"status": 429})
        return httpx.Response(200, json=load_fixture("pdl_match.json"))

    p = PDLProvider("k", client=client_with(handler), max_retries=2, sleep=no_sleep)
    assert p.enrich(ASHA).status is EnrichmentStatus.MATCHED
    assert calls["n"] == 3


def test_pdl_gives_up_after_retries():
    p = PDLProvider("k", client=client_with(lambda r: httpx.Response(503)), max_retries=1, sleep=no_sleep)
    with pytest.raises(ProviderError):
        p.enrich(ASHA)


def test_pdl_ignores_boolean_placeholder_fields():
    body = load_fixture("pdl_match.json")
    body["data"]["job_title"] = True  # PDL returns booleans for fields outside the plan
    p = PDLProvider("k", client=client_with(lambda r: httpx.Response(200, json=body)))
    assert p.enrich(ASHA).profile.job_title is None


def test_pdl_requires_api_key():
    with pytest.raises(AuthError):
        PDLProvider(None)


# ---------------------------------------------------------------- Apollo

def test_apollo_match():
    seen = {}

    def handler(request):
        seen["key"] = request.headers.get("x-api-key")
        seen["body"] = request.read().decode()
        return httpx.Response(200, json=load_fixture("apollo_match.json"))

    result = ApolloProvider("ak", client=client_with(handler)).enrich(RAHUL)
    assert seen["key"] == "ak" and '"first_name":"Rahul"' in seen["body"].replace(" ", "")
    assert result.status is EnrichmentStatus.MATCHED and result.confidence >= 8
    assert result.profile.job_title == "Embedded Systems Engineer"
    assert result.profile.company == "Sample Devices Ltd"
    assert result.profile.location == "Bengaluru, Karnataka, India"


def test_apollo_no_person_is_not_found():
    p = ApolloProvider("ak", client=client_with(lambda r: httpx.Response(200, json={"person": None})))
    result = p.enrich(RAHUL)
    assert result.status is EnrichmentStatus.NOT_FOUND and result.credits_used == 0


def test_apollo_name_mismatch_gives_low_score():
    body = load_fixture("apollo_match.json")
    body["person"]["name"] = "Someone Else"
    body["person"]["city"] = "Mumbai"
    p = ApolloProvider("ak", client=client_with(lambda r: httpx.Response(200, json=body)))
    result = p.enrich(RAHUL)
    # Adapters only report the score; the pipeline turns it into low_confidence (see test_provider_contract).
    assert result.status is EnrichmentStatus.MATCHED and result.confidence < 6


# ---------------------------------------------------------------- factory

def test_factory_picks_provider(settings):
    assert isinstance(get_provider(settings), MockProvider)
    pdl = settings.model_copy(update={"ENRICHMENT_PROVIDER": "pdl", "PDL_API_KEY": "k"})
    assert isinstance(get_provider(pdl), PDLProvider)
    apollo_no_key = settings.model_copy(update={"ENRICHMENT_PROVIDER": "apollo"})
    with pytest.raises(AuthError):
        get_provider(apollo_no_key)
    with pytest.raises(ValueError, match="available"):
        get_provider(settings.model_copy(update={"ENRICHMENT_PROVIDER": "nope"}))
