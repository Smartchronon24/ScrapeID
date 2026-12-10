# ScrapeID

ScrapeID is a Python prototype that takes identity details for a person (name, email, phone, company, role, city), searches for likely matching LinkedIn profiles, ranks them by confidence, and saves the profile you select as JSON.

> **Status:** the `main` branch preserves the original discovery-and-scrape prototype (v0.1.0). This branch adds its replacement, a consent-based [enrichment pipeline](#enrichment-pipeline-new) using licensed data providers (People Data Labs / Apollo.io). See [Notice](#notice) before running the prototype.

---

## How it works

```
Identity seed (name, email, phone, company, role, city)
        │
        ▼
Discovery engine ──► candidate profiles ──► confidence scoring (core/matcher.py)
        │                                             │
        │                                  you choose a candidate in the CLI
        ▼                                             ▼
   Profile scrape ─────────────────────────► JSON saved to data/
```

Two interchangeable engines implement the same interface (`engines/base.py`):

| Engine | File | How it searches and scrapes |
|---|---|---|
| `LOCAL_PLAYWRIGHT` (default) | `engines/playwright_engine.py` | Drives a local Chromium browser using a saved LinkedIn session |
| `REMOTE_API` | `engines/api_engine.py` | Uses Tavily search with Google X-Ray queries for discovery, and Firecrawl for scraping |

## Project structure

```
ScrapeID/
├── main.py                  # CLI entry point
├── pyproject.toml           # Package metadata and dependencies
├── .env.example             # Template for local configuration
├── config/
│   └── settings.py          # Environment-backed settings (pydantic-settings)
├── core/
│   ├── auth.py              # Browser login and session-state management
│   ├── matcher.py           # Confidence scoring for candidate profiles
│   └── models.py            # Shared Pydantic models
├── engines/
│   ├── base.py              # Abstract async engine interface
│   ├── playwright_engine.py # Local browser engine
│   └── api_engine.py        # Tavily + Firecrawl engine
├── utils/
│   ├── logger.py            # Logging setup
│   ├── storage.py           # JSON persistence
│   ├── urls.py              # Profile URL validation and normalisation
│   └── xray.py              # Google X-Ray query builder
├── enrichment/              # New consent-based enrichment pipeline (python -m enrichment)
│   ├── providers/           # Pluggable adapters (mock, pdl, apollo) + _template.py
│   └── fixtures/            # Fake records for the mock provider
├── examples/
│   └── sample_clients.csv   # Fake sample input
└── tests/                   # Offline test suite (pytest)
```

## Setup

Requires **Python 3.11+**.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e .
playwright install chromium
```

Create your local configuration from the template and fill in only what you need:

```bash
cp .env.example .env
```

| Variable | Purpose |
|---|---|
| `DEFAULT_ENGINE` | `LOCAL_PLAYWRIGHT` or `REMOTE_API` |
| `AUTH_STATE_PATH` | Where the browser session is stored (default `.auth/state.json`) |
| `OUTPUT_DIR` | Where JSON results are written (default `data`) |
| `HEADLESS` | Run the browser without a window (`true`/`false`) |
| `TAVILY_API_KEY` | Required for `REMOTE_API` discovery |
| `FIRECRAWL_API_KEY` | Required for `REMOTE_API` scraping |
| `FIRECRAWL_PROFILE_NAME` | Name of the persistent Firecrawl browser profile |
| `LOG_LEVEL` | `DEBUG`, `INFO`, `WARNING`, … |

## Usage

```bash
# Discover candidates and choose one to save
python main.py --name "Jane Doe" --location Chennai --engine LOCAL_PLAYWRIGHT

# Use the remote API engine
python main.py --name "Jane Doe" --email jane@example.com --engine REMOTE_API

# Scrape a known profile URL directly (REMOTE_API only)
python main.py --scrape-url https://www.linkedin.com/in/<id> --engine REMOTE_API
```

Run `python main.py --help` for all options.

Results are saved as JSON in `OUTPUT_DIR`, containing the selected candidate, its match details, and the scraped profile content.

## Enrichment pipeline (new)

The `enrichment/` package is the replacement for discovery and scraping. It takes consented contacts (name, email, phone, city), looks them up with a licensed data provider, and saves a minimised record as JSON.

```
input (CLI / CSV) → normalise → de-duplicate → consent check → cache + credit cap → provider adapter → quality rules → minimise → JSON + audit log
                                                                                    (pluggable: mock | pdl | apollo | …)
```

| Module | Responsibility |
|---|---|
| `ingest.py` | Read contacts from CSV; accepts common header variants; refuses files without a consent column |
| `normalize.py` | Clean names, emails and phones (E.164, `+91…`); hashed keys for email and phone |
| `providers/` | One adapter per provider behind a common interface, discovered automatically: `mock.py`, `pdl.py`, `apollo.py` |
| `providers/registry.py` | Finds adapters and builds the one named by `ENRICHMENT_PROVIDER` |
| `safeguards.py` | Lookup cache and monthly credit ledger, both kept separately per provider |
| `pipeline.py` | Runs the stages; skips invalid, duplicate, non-consented and under-18 contacts; applies `MIN_CONFIDENCE` and `REQUIRED_FIELDS` the same way for every provider |
| `storage.py` | One JSON file per contact in a folder per provider + JSON Lines audit log (hashed keys only) |
| `report.py` | Match rate, field coverage and cost per useful record |

### Usage

```bash
# One person (consent must be confirmed explicitly)
python -m enrichment --name "Asha Verma" --email asha.verma@example.com --city Chennai --consent

# A list: check the cost first, then run
python -m enrichment --csv examples/sample_clients.csv --dry-run
python -m enrichment --csv examples/sample_clients.csv --monthly-fee 100 --report-json data/pilot.json
```

| Exit code | Meaning |
|---|---|
| `0` | Run finished (including stopping at the monthly credit cap) |
| `2` | Usage or input problem: bad arguments, unknown provider, CSV format, missing API key, invalid setting, corrupted state file |
| `3` | Stopped by the provider account: invalid key / plan (401, 403) or out of credits (402) |

### CSV input

| Column | Required | Accepted headers (case-insensitive) | Notes |
|---|---|---|---|
| email | email or phone | `email`, `e-mail`, `email address`, `email id` | If a cell has several addresses, the first valid one is used |
| phone | email or phone | `phone`, `mobile`, `mobile number`, `contact number`, `whatsapp` | 10-digit numbers get `+91`; `9876543210.0` from Excel is fixed; `9.8E+09` is rejected |
| consent | **yes** | `consent`, `marketing consent`, `opt-in` | Only `yes`, `y`, `true`, `1`, `agreed`, `opt-in` count as consent; anything else means no |
| name | no | `name`, `full name`, `client name`, `student name` | Improves match accuracy |
| city | no | `city`, `location`, `town` | Sent as a location hint |
| age / minor | no | `age`, `minor` | Under 18 is skipped. A missing or unreadable age is treated as an adult |

The file may be saved as UTF-8 or as Excel's default Windows encoding. Blank lines are ignored.

### Output

- `data/enriched/<provider>/<key>.json`: one record per contact. Mock output goes to `mock/`, so it never mixes with real data.
- `data/state/cache.json`, `credits.json`, `audit.jsonl`: safeguards and audit trail.

Everything under `data/` is git-ignored.

### Safeguards and how edge cases are handled

| Situation | Behaviour |
|---|---|
| Same person twice in one file (also with different case) | Looked up once; the rest are counted as duplicates |
| Person seen before by email, now only by phone (or vice versa) | Served from cache; no new charge |
| Contact looked up before with this provider | Served from cache. `not_found`, `low_confidence` and `incomplete` are retried after `NOT_FOUND_RETRY_DAYS` (90) |
| Match below `MIN_CONFIDENCE` or missing `REQUIRED_FIELDS` | Stored as `low_confidence` / `incomplete` without profile data, for every provider alike |
| Switching provider (mock → PDL, Apollo → PDL) | Cache and credit counts are per provider, so old results never block new lookups; set `REUSE_MATCHES_FROM_OTHER_PROVIDERS=true` to avoid paying again for people already matched |
| Monthly credit cap reached | Remaining contacts are left for later; the run ends normally |
| Provider rejects the input (400 / 422) | Recorded as `invalid_request`, cached, never charged or retried |
| Rate limit (429), server error (5xx), timeout | Retried with back-off (honours `Retry-After`); if it still fails, recorded as `error` and retried next run |
| Invalid key (401 / 403) or out of credits (402) | Run stops immediately; exit code 3 |
| Malformed response or a bug while mapping one contact | That contact is recorded as `error`; the run continues |
| PDL returns `true` instead of a value (fields outside your plan) | Ignored; only real values are stored |
| Apollo contact without email | Skipped without a call (Apollo needs an email); no charge |
| Old and new city names (Bangalore / Bengaluru, Bombay / Mumbai) | Treated as the same city when scoring Apollo matches |
| Corrupted state file | Clear error naming the file; the run does not start |

### Provider independence

The pipeline is built so that no provider is baked in. Switching, adding or dropping a provider touches only `enrichment/providers/`.

| Design rule | What it means in practice |
|---|---|
| One interface | Every adapter implements `EnrichmentProvider.enrich(contact) -> EnrichmentResult` |
| One output shape | Adapters map responses into `EnrichedProfile`; stored records look the same for every provider (`schema_version: 1`) |
| One set of quality rules | Confidence is reported on a 0–10 scale; the pipeline (not the adapter) applies `MIN_CONFIDENCE` and `REQUIRED_FIELDS` |
| No provider settings in core config | Keys follow `<PROVIDER>_API_KEY`; generic settings (`REQUIRED_FIELDS`, `MIN_CONFIDENCE`) are translated by each adapter if its API supports them |
| Automatic discovery | Any module in `providers/` with a `PROVIDER_SPEC` is registered; no lists to edit |
| Separate state per provider | Cache, credit counts and output folders are kept per provider, so switching never mixes data or budgets |
| Guarded by tests | `tests/test_provider_contract.py` runs the same checks against every provider and fails if core code mentions a specific provider |

```bash
python -m enrichment --list-providers
```

**Switching providers** (e.g. Apollo.io → PDL):

1. Add `PDL_API_KEY=...` to `.env` and set `ENRICHMENT_PROVIDER=pdl`.
2. Optionally set `REUSE_MATCHES_FROM_OTHER_PROVIDERS=true`, so people the old provider already matched are not paid for again; their existing records are reused.
3. Run with `--dry-run` to see how many lookups the switch will cost.

**Adding a provider** (e.g. a new vendor called `acme`):

1. Copy `enrichment/providers/_template.py` to `enrichment/providers/acme.py`.
2. Fill in the API URL, the request and the mapping into `EnrichedProfile`; set `name = "acme"` and the `PROVIDER_SPEC`.
3. Add `ACME_API_KEY=...` to `.env` and set `ENRICHMENT_PROVIDER=acme`.
4. Add a `ProviderCase` with simulated responses in `tests/test_provider_contract.py` and run `python -m pytest`.

No other file changes. If the new provider returns a field the others do not, add it to `EnrichedProfile` in `models.py` (one place) and map it in the adapter.

### Switching to a real provider

1. Add the key to `.env` as `<PROVIDER>_API_KEY`, e.g. `PDL_API_KEY=...` or `APOLLO_API_KEY=...`
2. Set `ENRICHMENT_PROVIDER=pdl` (or `apollo`, or any name from `--list-providers`), or pass `--provider pdl`
3. Keep `MONTHLY_CREDIT_CAP` low and run a pilot with `--keep-raw` on about 100 contacts
4. Compare the stored raw responses with the field mapping in `providers/pdl.py` / `providers/apollo.py`, adjust if needed, then turn `KEEP_RAW` off

Until then the `mock` provider returns fake records from `enrichment/fixtures/mock_profiles.json`.

### Settings (`.env`)

| Variable | Default | Purpose |
|---|---|---|
| `ENRICHMENT_PROVIDER` | `mock` | Any provider from `--list-providers` (any letter case) |
| `<PROVIDER>_API_KEY` | – | API key for that provider, e.g. `PDL_API_KEY`, `APOLLO_API_KEY` |
| `MIN_CONFIDENCE` | `6` | Minimum match confidence (0–10), applied to every provider |
| `REQUIRED_FIELDS` | `job_title` | Matches missing these fields are stored as `incomplete` (providers that support it, such as PDL, also skip them for free). Old name `PDL_REQUIRED_FIELDS` still works |
| `MONTHLY_CREDIT_CAP` | `100` | Maximum paid lookups per provider per calendar month (UTC) |
| `NOT_FOUND_RETRY_DAYS` | `90` | When to retry contacts that were `not_found`, `low_confidence` or `incomplete` |
| `REUSE_MATCHES_FROM_OTHER_PROVIDERS` | `false` | When switching providers, reuse existing matches instead of paying again |
| `KEEP_FIELDS` | all profile fields | Fields to store, e.g. `job_title,skills`; unknown names are rejected at start-up |
| `KEEP_RAW` | `false` | Also store the full provider response (pilot only) |
| `DEFAULT_COUNTRY_CODE` / `DEFAULT_COUNTRY` | `91` / `india` | Phone prefix for 10-digit numbers; country hint for PDL |
| `ENRICHMENT_OUTPUT_DIR` / `ENRICHMENT_STATE_DIR` | `data/enriched` / `data/state` | Output and state locations |

### Known limitations

- **Field mapping is unverified against live APIs.** PDL and Apollo adapters follow the public docs and are tested against simulated responses. Run the pilot with `--keep-raw` to confirm.
- **The credit cap uses calendar months (UTC).** A provider's billing cycle may start on your signup date, so keep the cap below your plan limit.
- **Run one process at a time.** The cache and ledger are plain JSON files without locking.
- **No database yet.** Output is JSON only. `storage.JsonStore` can be replaced by a database store with the same `save()` / `load()` methods.
- **Interest scoring and segment export are future scope.**

### Tests

```bash
pip install -e ".[test]"
python -m pytest
```

The 112 tests run offline. They cover normalisation and CSV quirks, consent and age filtering, duplicates, caching and retry windows, credit caps per provider, and the PDL and Apollo adapters against simulated HTTP responses (matches, not found, rejected requests, auth and quota errors, rate limits with `Retry-After`, malformed responses and field mapping). Provider contract tests check that every provider behaves identically towards the pipeline, that a new provider plugs in without core changes, and that switching providers can reuse earlier matches.

## Security and data handling

- **Never commit secrets.** `.env`, browser session files in `.auth/`, and everything in `data/` are excluded by `.gitignore`. Only `.env.example` (with empty values) is tracked.
- `.auth/state.json` contains live login cookies. Treat it like a password and delete it when no longer needed.
- Files in `data/` contain personal information about real people. Keep them out of shared locations and delete them when they are no longer required.

## Notice

This prototype automates searching and scraping LinkedIn. Automated scraping is prohibited by LinkedIn's User Agreement, and profiling individuals without their consent can conflict with data-protection law, including India's Digital Personal Data Protection Act, 2023. The code is kept for reference only and is **not intended for production use**.

The [enrichment pipeline](#enrichment-pipeline-new) replaces discovery and scraping with consent-checked input, licensed provider APIs, and minimised output with an audit log.

## License

Licensed under the [Apache License 2.0](LICENSE).
