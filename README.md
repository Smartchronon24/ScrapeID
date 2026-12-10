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

## Security and data handling

- **Never commit secrets.** `.env`, browser session files in `.auth/`, and everything in `data/` are excluded by `.gitignore`. Only `.env.example` (with empty values) is tracked.
- `.auth/state.json` contains live login cookies. Treat it like a password and delete it when no longer needed.
- Files in `data/` contain personal information about real people. Keep them out of shared locations and delete them when they are no longer required.

## Notice

This prototype automates searching and scraping LinkedIn. Automated scraping is prohibited by LinkedIn's User Agreement, and profiling individuals without their consent can conflict with data-protection law, including India's Digital Personal Data Protection Act, 2023. The code is kept for reference only and is **not intended for production use**.

The project's next version replaces discovery and scraping with:

1. Consent-checked client lists as input
2. A provider adapter for licensed enrichment APIs (mock → People Data Labs / Apollo.io)
3. Minimised JSON / database output with an audit log

## License

Licensed under the [Apache License 2.0](LICENSE).
