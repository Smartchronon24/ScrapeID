# ScrapeID

ScrapeID is a Python prototype that takes identity details for a person (name, email, phone, company, role, city), searches for likely matching LinkedIn profiles, ranks them by confidence, and saves the profile you select as JSON.

> **Status: archived prototype (v0.1.0).**
> This repository preserves the original discovery-and-scrape version of the project. It is being replaced by a consent-based enrichment pipeline that uses licensed data providers (People Data Labs / Apollo.io). See [Notice](#notice) before running it.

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
└── utils/
    ├── logger.py            # Logging setup
    ├── storage.py           # JSON persistence
    ├── urls.py              # Profile URL validation and normalisation
    └── xray.py              # Google X-Ray query builder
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
input (CLI / CSV) → normalise → consent check → cache + credit cap → provider adapter → minimise → JSON + audit log
                                                                      mock | PDL | Apollo.io
```

| Module | Responsibility |
|---|---|
| `ingest.py` | Read contacts from CSV (`name,email,phone,city,consent[,age\|minor]`) |
| `normalize.py` | Clean names, lowercase emails, phones to E.164 (`+91…`), hashed contact keys |
| `providers/` | One adapter per provider behind a common interface: `mock.py`, `pdl.py`, `apollo.py` |
| `safeguards.py` | Lookup cache (never pay twice) and monthly credit ledger |
| `pipeline.py` | Runs the stages; skips invalid, non-consented and under-18 contacts |
| `storage.py` | One JSON file per contact + JSON Lines audit log (hashed keys only) |
| `report.py` | Match rate, field coverage and cost per useful record |

### Usage

```bash
# One person (consent must be confirmed explicitly)
python -m enrichment --name "Asha Verma" --email asha.verma@example.com --city Chennai --consent

# A list; check the cost first, then run
python -m enrichment --csv examples/sample_clients.csv --dry-run
python -m enrichment --csv examples/sample_clients.csv --monthly-fee 100 --report-json data/pilot.json
```

Output goes to `data/enriched/<key>.json`; cache, credit ledger and audit log go to `data/state/` (both git-ignored).

### Switching to a real provider

1. Add the key to `.env`: `PDL_API_KEY=...` or `APOLLO_API_KEY=...`
2. Set `ENRICHMENT_PROVIDER=pdl` (or `apollo`), or pass `--provider pdl`
3. Keep `MONTHLY_CREDIT_CAP` low and run a pilot with `--keep-raw` on ~100 contacts
4. Compare the stored raw responses with the field mapping in `providers/pdl.py` / `providers/apollo.py` and adjust if needed

Until then the `mock` provider returns fake records from `enrichment/fixtures/mock_profiles.json`.

### Tests

```bash
pip install -e ".[test]"
python -m pytest
```

The tests run offline. PDL and Apollo adapters are tested against simulated HTTP responses (`tests/fixtures/`), covering matches, not-found, auth and quota errors, rate-limit retries and field mapping.

## Security and data handling

- **Never commit secrets.** `.env`, browser session files in `.auth/`, and everything in `data/` are excluded by `.gitignore`. Only `.env.example` (with empty values) is tracked.
- `.auth/state.json` contains live login cookies. Treat it like a password and delete it when no longer needed.
- Files in `data/` contain personal information about real people. Keep them out of shared locations and delete them when they are no longer required.

## Notice

This prototype automates searching and scraping LinkedIn. Automated scraping is prohibited by LinkedIn's User Agreement, and profiling individuals without their consent can conflict with data-protection law, including India's Digital Personal Data Protection Act, 2023. The code is kept for reference only and is **not intended for production use**.

The [enrichment pipeline](#enrichment-pipeline-new) replaces discovery and scraping with consent-checked input, licensed provider APIs, and minimised output with an audit log.

## License

Licensed under the [Apache License 2.0](LICENSE).
