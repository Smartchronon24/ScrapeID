"""Async HTTP clients for remote profile search and scraping APIs."""

import asyncio
import json
from typing import TypedDict

import httpx

from config import settings
from core.matcher import CandidateMatch, EntityMatcher
from core.models import RawProfileData, SearchResult, TargetQuery
from engines.base import BaseEngine
from engines.playwright_engine import (
    _extract_profile_data,
    _extract_section_expansion_links,
    _merge_section_text,
)
from utils.logger import get_logger
from utils.urls import canonical_linkedin_profile_url
from utils.xray import build_linkedin_xray_query

logger = get_logger(__name__)

_FIRECRAWL_LINKEDIN_LOGIN_URL = "https://www.linkedin.com/login"


class _FirecrawlPageCapture(TypedDict):
    """Rendered page data returned by a Firecrawl browser session."""

    url: str
    title: str
    authenticated: bool
    html: str


_CAPTURE_PROFILE_PAGE_CODE = r"""
const targetUrl = __TARGET_URL__;
if (targetUrl) {
  await page.goto(targetUrl, { waitUntil: "domcontentloaded" });
}
await page.waitForTimeout(1000);

const mainSelector = "main .scaffold-layout__main, .scaffold-layout__main, main";
async function scrollToBottom() {
  let stableRounds = 0;
  let previousHeight = -1;
  for (let round = 0; round < 80 && stableRounds < 4; round++) {
    const before = await page.evaluate(() => {
      const pane = document.querySelector("main .scaffold-layout__main")
        || document.querySelector(".scaffold-layout__main")
        || document.querySelector("main");
      const doc = document.scrollingElement || document.documentElement;
      const style = pane ? getComputedStyle(pane) : null;
      const paneScrollable = pane && style && /(auto|scroll)/.test(style.overflowY)
        && pane.scrollHeight > pane.clientHeight + 2;
      const scroller = paneScrollable ? pane : doc;
      return {
        height: scroller.scrollHeight,
        top: scroller.scrollTop,
        viewport: scroller.clientHeight
      };
    });
    await page.evaluate(() => {
      const pane = document.querySelector("main .scaffold-layout__main")
        || document.querySelector(".scaffold-layout__main")
        || document.querySelector("main");
      const doc = document.scrollingElement || document.documentElement;
      const style = pane ? getComputedStyle(pane) : null;
      const paneScrollable = pane && style && /(auto|scroll)/.test(style.overflowY)
        && pane.scrollHeight > pane.clientHeight + 2;
      const scroller = paneScrollable ? pane : doc;
      scroller.scrollTop += Math.max(600, scroller.clientHeight * 0.8);
    });
    await page.waitForTimeout(650);
    const after = await page.evaluate(() => {
      const pane = document.querySelector("main .scaffold-layout__main")
        || document.querySelector(".scaffold-layout__main")
        || document.querySelector("main");
      const doc = document.scrollingElement || document.documentElement;
      const style = pane ? getComputedStyle(pane) : null;
      const paneScrollable = pane && style && /(auto|scroll)/.test(style.overflowY)
        && pane.scrollHeight > pane.clientHeight + 2;
      const scroller = paneScrollable ? pane : doc;
      return {
        height: scroller.scrollHeight,
        top: scroller.scrollTop,
        viewport: scroller.clientHeight
      };
    });
    if (after.top + after.viewport >= after.height - 2
        && after.height <= Math.max(before.height, previousHeight)) {
      stableRounds++;
    } else {
      stableRounds = 0;
    }
    previousHeight = after.height;
  }
}

await page.locator(mainSelector).first().waitFor({ state: "visible", timeout: 20000 });
await scrollToBottom();
const actions = await page.locator("main a, main button, main [role='button']").all();
for (const action of actions) {
  if (!await action.isVisible()) continue;
  const label = (await action.innerText()).replace(/\s+/g, " ").trim();
  if (!/^(show all|see all)\b/i.test(label)) continue;
  const href = await action.getAttribute("href");
  if (href && new URL(href, await page.url()).pathname !== new URL(await page.url()).pathname) {
    continue;
  }
  await action.click();
  await page.waitForTimeout(500);
}
await scrollToBottom();
JSON.stringify({
  url: await page.url(),
  title: await page.title(),
  authenticated: (await page.context().cookies("https://www.linkedin.com"))
    .some(cookie => cookie.name === "li_at"),
  html: await page.locator(mainSelector).first().evaluate(element => element.outerHTML)
})
"""


def _firecrawl_session_id(payload: object) -> str | None:
    """Extract the ID of a Firecrawl standalone browser session."""
    if not isinstance(payload, dict):
        return None
    session_id = payload.get("id")
    return session_id if isinstance(session_id, str) and session_id else None


def _raise_firecrawl_error(response: httpx.Response) -> None:
    """Raise a useful API error without exposing request credentials."""
    try:
        response.raise_for_status()
    except httpx.HTTPStatusError as error:
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        api_error = payload.get("error") if isinstance(payload, dict) else None
        code = payload.get("code") if isinstance(payload, dict) else None
        detail = str(api_error) if isinstance(api_error, str) else error.response.reason_phrase
        if isinstance(code, str) and code:
            detail = f"{code}: {detail}"
        raise RuntimeError(
            f"Firecrawl API returned HTTP {response.status_code}: {detail}"
        ) from error


class ApiEngine(BaseEngine):
    """Remote API engine with configured Tavily and Firecrawl HTTP clients."""

    def __init__(self) -> None:
        self._tavily_api_key = settings.TAVILY_API_KEY
        self._firecrawl_api_key = settings.FIRECRAWL_API_KEY
        self._firecrawl_client = httpx.AsyncClient(
            base_url="https://api.firecrawl.dev/v2",
            headers=(
                {"Authorization": f"Bearer {self._firecrawl_api_key}"}
                if self._firecrawl_api_key
                else {}
            ),
            timeout=httpx.Timeout(120.0),
        )
        self._tavily_client = httpx.AsyncClient(
            base_url="https://api.tavily.com",
            headers={"Content-Type": "application/json"},
            timeout=httpx.Timeout(30.0),
        )
        self._matcher = EntityMatcher()
        logger.info(
            "API engine initialized (Tavily key: %s, Firecrawl key: %s)",
            "configured" if self._tavily_api_key else "missing",
            "configured" if self._firecrawl_api_key else "missing",
        )

    async def search_profile(self, query: TargetQuery) -> list[CandidateMatch]:
        """Search Tavily for LinkedIn profiles and rank the matching candidates."""
        if not self._tavily_api_key:
            logger.warning("Skipping Tavily discovery because TAVILY_API_KEY is missing")
            return []

        xray_query = build_linkedin_xray_query(query)
        logger.info("Starting Tavily LinkedIn X-Ray discovery")
        response = await self._tavily_client.post(
            "/search",
            json={
                "api_key": self._tavily_api_key,
                "query": xray_query,
                "search_depth": "advanced",
                "max_results": 10,
            },
        )
        response.raise_for_status()
        payload = response.json()
        raw_results = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(raw_results, list):
            raise ValueError("Tavily response did not contain a results list")

        results: list[SearchResult] = []
        seen_urls: set[str] = set()
        for item in raw_results:
            if not isinstance(item, dict):
                continue
            raw_url = item.get("url")
            if not isinstance(raw_url, str):
                continue
            profile_url = canonical_linkedin_profile_url(raw_url)
            if profile_url is None or profile_url in seen_urls:
                continue

            title = item.get("title")
            snippet = item.get("content")
            title = title if isinstance(title, str) else ""
            snippet = snippet if isinstance(snippet, str) else ""
            results.append(
                SearchResult(
                    platform="linkedin",
                    profile_url=profile_url,
                    display_name=title,
                    title=title,
                    snippet=snippet,
                )
            )
            seen_urls.add(profile_url)

        candidates = self._matcher.rank_candidates(query, results)
        logger.info("Tavily discovery found %d LinkedIn profiles", len(candidates))
        return candidates

    async def setup_firecrawl_linkedin_session(self) -> None:
        """Create a persistent Firecrawl profile and let the user log in manually."""
        self._require_firecrawl_key()
        logger.info("Starting Firecrawl LinkedIn session setup")
        session_id, session_data = await self._create_firecrawl_browser_session(
            save_changes=True
        )
        try:
            await self._execute_browser_code(
                session_id,
                "await page.goto('https://www.linkedin.com/login'); "
                "await page.wait_for_timeout(1000); "
                "JSON.stringify({url: await page.url()})",
            )
            live_view_url = session_data.get(
                "interactiveLiveViewUrl"
            ) or session_data.get("liveViewUrl")
            if not isinstance(live_view_url, str) or not live_view_url:
                raise RuntimeError(
                    "Firecrawl did not return a browser live-view URL"
                )
            print(
                "\nOpen this Firecrawl browser session and sign in to LinkedIn "
                "manually:\n"
            )
            print(live_view_url)
            await asyncio.to_thread(
                input,
                "\nAfter login is complete, return here and press Enter to save "
                "the Firecrawl session...",
            )
            validation = await self._execute_browser_code(
                session_id,
                "await page.goto('https://www.linkedin.com/feed/', "
                "{waitUntil: 'domcontentloaded'}); "
                "await page.waitForTimeout(1500); "
                "JSON.stringify({"
                "url: await page.url(), "
                "authenticated: (await page.context().cookies("
                "'https://www.linkedin.com')).some(cookie => cookie.name === 'li_at')"
                "})",
            )
            validation_result = validation.get("result")
            if not isinstance(validation_result, str):
                raise RuntimeError("Could not verify the Firecrawl LinkedIn session")
            try:
                session_state = json.loads(validation_result)
            except json.JSONDecodeError as error:
                raise RuntimeError(
                    "Firecrawl returned invalid LinkedIn session verification data"
                ) from error
            if (
                not isinstance(session_state, dict)
                or not session_state.get("authenticated")
                or "/feed" not in str(session_state.get("url", "")).casefold()
            ):
                raise RuntimeError(
                    "LinkedIn login was not confirmed in Firecrawl. Complete login "
                    "and any verification in the live browser, then rerun setup."
                )
        finally:
            await self._close_firecrawl_browser_session(session_id)
        logger.info(
            "Saved Firecrawl LinkedIn session profile %r",
            settings.FIRECRAWL_PROFILE_NAME,
        )

    async def scrape_profile(self, profile_url: str) -> RawProfileData:
        """Scrape and expand LinkedIn profile sections through Firecrawl Interact."""
        self._require_firecrawl_key()
        canonical_url = canonical_linkedin_profile_url(profile_url)
        if canonical_url is None:
            raise ValueError("Only LinkedIn profile URLs can be scraped")

        logger.info("Starting Firecrawl profile extraction")
        session_id, _ = await self._create_firecrawl_browser_session(
            save_changes=False
        )

        try:
            initial_capture = await self._capture_profile_page(
                session_id,
                target_url=canonical_url,
            )
            page_url = initial_capture["url"].casefold()
            if (
                not initial_capture["authenticated"]
                or "/login" in page_url
                or "/checkpoint/" in page_url
                or initial_capture["title"].casefold() == "join linkedin"
            ):
                raise RuntimeError(
                    "Firecrawl returned LinkedIn's logged-out page instead of the "
                    "profile. Run --firecrawl-login-setup and confirm the login."
                )
            initial_html = initial_capture["html"]
            data = _extract_profile_data(initial_html)
            sections = data.get("sections")
            if not isinstance(sections, dict):
                sections = {}
                data["sections"] = sections
            if not any(
                isinstance(text, str) and text.strip()
                for text in sections.values()
            ):
                raise RuntimeError(
                    "Firecrawl authenticated but extracted no profile sections. "
                    "LinkedIn may be limiting this browser session."
                )
            section_links = _extract_section_expansion_links(
                initial_html,
                initial_capture["url"],
            )

            for section_name, detail_url in section_links.items():
                detail_capture = await self._capture_profile_page(
                    session_id,
                    target_url=detail_url,
                )
                detail_data = _extract_profile_data(detail_capture["html"])
                detail_sections = detail_data.get("sections")
                if not isinstance(detail_sections, dict):
                    continue
                detail_text = detail_sections.get(section_name)
                if isinstance(detail_text, str) and detail_text:
                    existing = sections.get(section_name)
                    sections[section_name] = _merge_section_text(
                        existing if isinstance(existing, str) else "",
                        detail_text,
                    )

            data["scrape_engine"] = "firecrawl_browser"
            logger.info(
                "Firecrawl Interact captured %d profile sections",
                len(
                    [
                        text
                        for text in sections.values()
                        if isinstance(text, str) and text
                    ]
                ),
            )
            return RawProfileData(profile_url=canonical_url, data=data)
        finally:
            await self._close_firecrawl_browser_session(session_id)

    def _require_firecrawl_key(self) -> None:
        if not self._firecrawl_api_key:
            raise RuntimeError("FIRECRAWL_API_KEY is required for remote scraping")

    async def _create_firecrawl_browser_session(
        self, *, save_changes: bool
    ) -> tuple[str, dict[str, object]]:
        response = await self._firecrawl_client.post(
            "/interact",
            json={
                "ttl": 3600,
                "activityTtl": 900,
                "profile": {
                    "name": settings.FIRECRAWL_PROFILE_NAME,
                    "saveChanges": save_changes,
                },
            },
        )
        _raise_firecrawl_error(response)
        payload = response.json()
        session_id = _firecrawl_session_id(payload)
        if not session_id or not isinstance(payload, dict):
            raise RuntimeError("Firecrawl did not return a browser session ID")
        return session_id, payload

    async def _execute_browser_code(
        self, session_id: str, code: str
    ) -> dict[str, object]:
        response = await self._firecrawl_client.post(
            f"/interact/{session_id}/execute",
            json={"code": code, "language": "node", "timeout": 120},
        )
        _raise_firecrawl_error(response)
        payload = response.json()
        if not isinstance(payload, dict):
            raise RuntimeError("Firecrawl browser execution returned invalid JSON")
        error = payload.get("error")
        if payload.get("success") is False or (
            isinstance(error, str) and error
        ):
            raise RuntimeError(
                f"Firecrawl browser execution failed: {error or 'unknown error'}"
            )
        exit_code = payload.get("exitCode")
        if isinstance(exit_code, int) and exit_code != 0:
            raise RuntimeError(
                f"Firecrawl browser execution exited with code {exit_code}"
            )
        return payload

    async def _capture_profile_page(
        self,
        session_id: str,
        *,
        target_url: str | None = None,
    ) -> _FirecrawlPageCapture:
        target_literal = json.dumps(target_url)
        code = _CAPTURE_PROFILE_PAGE_CODE.replace(
            "__TARGET_URL__", target_literal
        )
        payload = await self._execute_browser_code(session_id, code)
        result = payload.get("result")
        if not isinstance(result, str):
            result = payload.get("stdout")
        if not isinstance(result, str) or not result.strip():
            raise RuntimeError("Firecrawl Interact returned no profile page content")
        try:
            capture = json.loads(result)
        except json.JSONDecodeError as error:
            raise RuntimeError(
                "Firecrawl Interact returned invalid profile page JSON"
            ) from error
        if (
            not isinstance(capture, dict)
            or not isinstance(capture.get("html"), str)
            or not isinstance(capture.get("url"), str)
            or not isinstance(capture.get("title"), str)
            or not isinstance(capture.get("authenticated"), bool)
        ):
            raise RuntimeError("Firecrawl Interact returned incomplete page content")
        return {
            "html": capture["html"],
            "url": capture["url"],
            "title": capture["title"],
            "authenticated": capture["authenticated"],
        }

    async def _close_firecrawl_browser_session(self, session_id: str) -> None:
        response = await self._firecrawl_client.delete(
            f"/interact/{session_id}"
        )
        _raise_firecrawl_error(response)

    async def close(self) -> None:
        """Close both remote API clients."""
        try:
            await self._tavily_client.aclose()
        finally:
            await self._firecrawl_client.aclose()
        logger.info("API engine closed")
