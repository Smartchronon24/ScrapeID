"""Command-line entry point for ScrapeID profile discovery."""

import argparse
import asyncio
import json
from collections.abc import Sequence

from config import EngineType, settings
from core.auth import LinkedInAuthManager
from core.matcher import CandidateMatch
from core.models import TargetQuery
from engines.api_engine import ApiEngine
from engines.base import BaseEngine
from engines.playwright_engine import PlaywrightEngine
from utils.logger import configure_logging, get_logger
from utils.storage import save_profile_json

logger = get_logger(__name__)
_MAX_PROFILE_CHOICES = 10


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Discover likely LinkedIn profiles from identity seed details."
    )
    parser.add_argument("--name", help="Target person's name")
    parser.add_argument("--company", help="Target company")
    parser.add_argument("--email", help="Target email address")
    parser.add_argument("--phone", help="Target phone number")
    parser.add_argument("--role", help="Target role or job title")
    parser.add_argument(
        "--location",
        "--city",
        dest="location",
        help="Filter profiles by city or location",
    )
    parser.add_argument("--keywords", help="Additional identity search keywords")
    parser.add_argument(
        "--scrape-url",
        help="Scrape a LinkedIn profile directly with Firecrawl, skipping discovery",
    )
    parser.add_argument(
        "--firecrawl-login-setup",
        action="store_true",
        help="Create the persistent Firecrawl LinkedIn session using its live browser",
    )
    parser.add_argument(
        "--engine",
        choices=[engine.value for engine in EngineType],
        default=settings.DEFAULT_ENGINE.value,
        help="Discovery engine (default: configured DEFAULT_ENGINE)",
    )
    parser.add_argument(
        "--keep-browser-open",
        action="store_true",
        help="Keep the local LinkedIn results page open until the browser is closed",
    )
    return parser


def _create_engine(
    engine_name: str, *, keep_browser_open: bool = False
) -> BaseEngine:
    engine_type = EngineType(engine_name)
    if engine_type is EngineType.LOCAL_PLAYWRIGHT:
        return PlaywrightEngine(
            LinkedInAuthManager(),
            keep_browser_open=keep_browser_open,
        )
    return ApiEngine()


async def _prompt_profile_selection(
    matches: list[CandidateMatch],
) -> int | None:
    """Prompt for a 1-based candidate number; return its zero-based index."""
    while True:
        try:
            answer = await asyncio.to_thread(
                input,
                f"Choose a profile to scrape (1-{len(matches)}, or q to skip): ",
            )
        except EOFError:
            logger.warning("No interactive input available; skipping profile scraping")
            return None

        answer = answer.strip().casefold()
        if answer in {"q", "quit", "skip"}:
            return None
        try:
            selection = int(answer)
        except ValueError:
            print(f"Enter a number from 1 to {len(matches)}, or q to skip.")
            continue
        if 1 <= selection <= len(matches):
            return selection - 1
        print(f"Enter a number from 1 to {len(matches)}, or q to skip.")


async def main(argv: Sequence[str] | None = None) -> None:
    """Discover profiles, prompt for one, and scrape the selected profile."""
    configure_logging(settings.LOG_LEVEL)
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.firecrawl_login_setup:
        if args.scrape_url:
            parser.error("--firecrawl-login-setup cannot be combined with --scrape-url")
        if args.engine != EngineType.REMOTE_API.value:
            parser.error("--firecrawl-login-setup requires --engine REMOTE_API")
        if not settings.FIRECRAWL_API_KEY:
            parser.error(
                "configure FIRECRAWL_API_KEY in .env to set up the Firecrawl session"
            )
        try:
            async with ApiEngine() as firecrawl_engine:
                await firecrawl_engine.setup_firecrawl_linkedin_session()
        except Exception:
            logger.exception("Firecrawl LinkedIn session setup failed")
            raise
        return

    if args.scrape_url:
        if args.engine != EngineType.REMOTE_API.value:
            parser.error("--scrape-url requires --engine REMOTE_API")
        if not settings.FIRECRAWL_API_KEY:
            parser.error("configure FIRECRAWL_API_KEY in .env to use --scrape-url")
        try:
            async with ApiEngine() as firecrawl_engine:
                scraped_profile = await firecrawl_engine.scrape_profile(
                    args.scrape_url
                )
            record = {
                "scraped_profile": scraped_profile.model_dump(mode="json"),
            }
            output_path = save_profile_json(
                record,
                scraped_profile.profile_url,
                settings.OUTPUT_DIR,
            )
            logger.info("Saved Firecrawl profile data to %s", output_path)
            print(json.dumps(record, indent=2, ensure_ascii=False))
        except Exception:
            logger.exception("Firecrawl profile scrape failed")
            raise
        return

    if not any(
        (
            args.name,
            args.company,
            args.email,
            args.phone,
            args.role,
            args.location,
            args.keywords,
        )
    ):
        parser.error("provide at least one identity seed such as --name or --email")
    if args.keep_browser_open and args.engine != EngineType.LOCAL_PLAYWRIGHT.value:
        parser.error("--keep-browser-open is only available with LOCAL_PLAYWRIGHT")

    query = TargetQuery(
        name=args.name,
        company=args.company,
        email=args.email,
        phone=args.phone,
        role=args.role,
        location=args.location,
        keywords=args.keywords,
    )
    engine = _create_engine(
        args.engine,
        keep_browser_open=args.keep_browser_open,
    )

    try:
        async with engine as active_engine:
            matches = (await active_engine.search_profile(query))[
                :_MAX_PROFILE_CHOICES
            ]
            print(
                json.dumps(
                    [
                        {
                            "number": index,
                            **match.model_dump(mode="json"),
                        }
                        for index, match in enumerate(matches, start=1)
                    ],
                    indent=2,
                    ensure_ascii=False,
                )
            )
            if not matches:
                logger.info("No profiles found; skipping selection and scraping")
                return

            selected_index = await _prompt_profile_selection(matches)
            if selected_index is None:
                logger.info("No profile selected; skipping scraping")
                return

            selected_profile = matches[selected_index]
            logger.info("Scraping selected profile number %d", selected_index + 1)
            try:
                scraped_profile = await active_engine.scrape_profile(
                    selected_profile.profile_url
                )
            except RuntimeError as error:
                logger.warning("Selected profile was not scraped: %s", error)
                return

            record = {
                "selected_option": selected_index + 1,
                "candidate": selected_profile.model_dump(mode="json"),
                "scraped_profile": scraped_profile.model_dump(mode="json"),
            }
            output_path = save_profile_json(
                record,
                selected_profile.profile_url,
                settings.OUTPUT_DIR,
            )
            logger.info("Saved selected profile data to %s", output_path)
            print(
                json.dumps(
                    record,
                    indent=2,
                    ensure_ascii=False,
                )
            )
    except Exception:
        logger.exception("Profile discovery failed")
        raise


if __name__ == "__main__":
    asyncio.run(main())
