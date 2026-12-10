"""Local browser engine with managed LinkedIn authentication."""

import re
from types import TracebackType
from urllib.parse import quote_plus, urljoin, urlparse

from bs4 import BeautifulSoup
from bs4.element import Tag
from playwright.async_api import (
    BrowserContext,
    Page,
    Playwright,
    TimeoutError as PlaywrightTimeoutError,
    async_playwright,
)

from core.auth import LinkedInAuthManager
from core.matcher import CandidateMatch, EntityMatcher
from core.models import RawProfileData, SearchResult, TargetQuery
from engines.base import BaseEngine
from utils.logger import get_logger
from utils.urls import canonical_linkedin_profile_url

logger = get_logger(__name__)

_LINKEDIN_FEED_URL = "https://www.linkedin.com/feed/"
_SCROLL_PAUSE_MS = 650
_STABLE_SCROLL_ROUNDS = 4
_PROFILE_SECTION_NAMES = (
    "about",
    "activity",
    "courses",
    "education",
    "experience",
    "featured",
    "honors & awards",
    "interests",
    "licenses & certifications",
    "licenses and certifications",
    "organizations",
    "patents",
    "projects",
    "publications",
    "recommendations",
    "skills",
    "top skills",
    "volunteering",
)
_EXPANDABLE_PROFILE_SECTIONS = (
    "experience",
    "education",
    "projects",
    "skills",
    "interests",
)
_HIDE_PROFILE_ASIDE_CSS = """
aside,
.scaffold-layout__aside,
.scaffold-layout__sidebar,
.right-rail {
    display: none !important;
}
"""
_PROFILE_SCROLL_STATE_JS = """() => {
    const pane = document.querySelector('main .scaffold-layout__main')
        || document.querySelector('.scaffold-layout__main')
        || document.querySelector('main');
    const documentScroller = document.scrollingElement || document.documentElement;
    const paneStyle = pane ? window.getComputedStyle(pane) : null;
    const paneIsScrollable = pane
        && paneStyle
        && /(auto|scroll)/.test(paneStyle.overflowY)
        && pane.scrollHeight > pane.clientHeight + 2;
    const scroller = paneIsScrollable ? pane : documentScroller;
    return {
        paneHeight: pane ? pane.scrollHeight : 0,
        pageHeight: scroller.scrollHeight,
        scrollTop: scroller.scrollTop,
        viewportHeight: scroller.clientHeight,
        paneIsScrollable: Boolean(paneIsScrollable)
    };
}"""
_SCROLL_PROFILE_PANE_JS = """() => {
    const pane = document.querySelector('main .scaffold-layout__main')
        || document.querySelector('.scaffold-layout__main')
        || document.querySelector('main');
    const documentScroller = document.scrollingElement || document.documentElement;
    const paneStyle = pane ? window.getComputedStyle(pane) : null;
    const paneIsScrollable = pane
        && paneStyle
        && /(auto|scroll)/.test(paneStyle.overflowY)
        && pane.scrollHeight > pane.clientHeight + 2;
    const scroller = paneIsScrollable ? pane : documentScroller;
    scroller.scrollTop += Math.max(600, scroller.clientHeight * 0.8);
}"""
_RESET_PROFILE_SCROLL_JS = """() => {
    const pane = document.querySelector('main .scaffold-layout__main')
        || document.querySelector('.scaffold-layout__main')
        || document.querySelector('main');
    const documentScroller = document.scrollingElement || document.documentElement;
    const paneStyle = pane ? window.getComputedStyle(pane) : null;
    const paneIsScrollable = pane
        && paneStyle
        && /(auto|scroll)/.test(paneStyle.overflowY)
        && pane.scrollHeight > pane.clientHeight + 2;
    const scroller = paneIsScrollable ? pane : documentScroller;
    scroller.scrollTop = 0;
}"""


class PlaywrightEngine(BaseEngine):
    """Playwright engine that owns its async Playwright and browser lifecycles."""

    def __init__(
        self,
        auth_manager: LinkedInAuthManager,
        *,
        keep_browser_open: bool = False,
    ) -> None:
        self._auth_manager = auth_manager
        self._keep_browser_open = keep_browser_open
        self._playwright: Playwright | None = None
        self._context: BrowserContext | None = None
        self._results_page: Page | None = None
        self._matcher = EntityMatcher()

    async def __aenter__(self) -> "PlaywrightEngine":
        self._playwright = await async_playwright().start()
        try:
            self._context = await self._auth_manager.ensure_authenticated_context(
                self._playwright
            )
        except Exception:
            await self.close()
            raise
        logger.info("Playwright engine started")
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if (
            self._keep_browser_open
            and exc_type is None
            and self._results_page is not None
        ):
            logger.info("LinkedIn results are open; close the browser window to exit")
            await self._results_page.wait_for_event("close")
        await self.close()

    async def search_profile(self, query: TargetQuery) -> list[CandidateMatch]:
        """Search LinkedIn's global search bar and rank People results."""
        if self._context is None:
            raise RuntimeError("PlaywrightEngine must be entered before searching")

        search_terms = (
            query.name,
            query.email,
            query.phone,
            query.company,
            query.role,
            query.keywords,
        )
        search_text = " ".join(
            term.strip() for term in search_terms if term and term.strip()
        )
        if not search_text:
            raise ValueError("At least one search term is required")

        people_results_url = (
            "https://www.linkedin.com/search/results/people/"
            f"?keywords={quote_plus(search_text)}&origin=GLOBAL_SEARCH_HEADER"
        )
        logger.info("Starting LinkedIn people search through the global search bar")

        page = await self._context.new_page()
        keep_page_open = False
        try:
            await page.goto(_LINKEDIN_FEED_URL, wait_until="domcontentloaded")
            search_box = page.locator(
                "input.search-global-typeahead__input, "
                "input[placeholder='Search'], "
                "input[aria-label*='Search']"
            ).first
            await search_box.wait_for(state="visible", timeout=20_000)
            await search_box.fill(search_text)
            await search_box.press("Enter")

            try:
                await page.wait_for_url("**/search/results/**", timeout=15_000)
            except PlaywrightTimeoutError:
                logger.info(
                    "Opening the LinkedIn People results for the submitted search"
                )
                await page.goto(people_results_url, wait_until="domcontentloaded")
            else:
                if "/search/results/people/" not in page.url:
                    people_tab = page.locator(
                        'a[href*="/search/results/people/"]'
                    ).first
                    if await people_tab.count() > 0:
                        await people_tab.click()
                        try:
                            await page.wait_for_url(
                                "**/search/results/people/**", timeout=10_000
                            )
                        except PlaywrightTimeoutError:
                            await page.goto(
                                people_results_url, wait_until="domcontentloaded"
                            )
                    else:
                        await page.goto(
                            people_results_url, wait_until="domcontentloaded"
                        )

            await page.locator("main, [role='main']").first.wait_for(
                state="visible", timeout=20_000
            )
            if query.location and not await _apply_linkedin_location_filter(
                page, query.location
            ):
                logger.warning(
                    "Could not apply LinkedIn location filter for %r; "
                    "returning no candidates rather than unfiltered results",
                    query.location,
                )
                return []
            try:
                await page.locator('a[href*="/in/"]').first.wait_for(
                    state="attached", timeout=5_000
                )
            except PlaywrightTimeoutError:
                logger.info("No profile links appeared in LinkedIn People results")
            html = await page.content()
            results = _parse_linkedin_results(html)
            candidates = self._matcher.rank_candidates(query, results)
            self._results_page = page
            keep_page_open = True
        finally:
            if not keep_page_open:
                await page.close()

        logger.info("LinkedIn People search found %d profiles", len(candidates))
        return candidates

    async def scrape_profile(self, profile_url: str) -> RawProfileData:
        """Scroll a profile to load its sections and extract profile-focused data."""
        if self._context is None:
            raise RuntimeError("PlaywrightEngine must be entered before scraping")
        canonical_url = canonical_linkedin_profile_url(profile_url)
        if canonical_url is None:
            raise ValueError("Only LinkedIn profile URLs can be scraped")

        page = await self._context.new_page()
        try:
            await page.goto(canonical_url, wait_until="domcontentloaded")
            current_url = page.url.casefold()
            if "/login" in current_url or "/checkpoint/" in current_url:
                raise RuntimeError("LinkedIn requires authentication to view this profile")
            await page.locator("main").first.wait_for(
                state="visible", timeout=20_000
            )
            await self._scroll_profile_to_load(page)
            html = await page.content()
            data = _extract_profile_data(html)
            detail_links = _extract_section_expansion_links(html, page.url)
            inline_sections = await self._expand_inline_profile_sections(page)
            if inline_sections:
                await self._scroll_profile_to_load(page)
                data = _extract_profile_data(await page.content())

            for section_name, detail_url in detail_links.items():
                detail_text = await self._scrape_expanded_section(
                    detail_url, section_name
                )
                if detail_text:
                    data["sections"][section_name] = _merge_section_text(
                        data["sections"].get(section_name, ""),
                        detail_text,
                    )
            for section_name, detail_text in inline_sections.items():
                data["sections"][section_name] = _merge_section_text(
                    data["sections"].get(section_name, ""),
                    detail_text,
                )
            logger.info(
                "Captured LinkedIn profile data with %d sections",
                len(data["sections"]),
            )
            return RawProfileData(profile_url=canonical_url, data=data)
        finally:
            await page.close()

    async def _scroll_profile_to_load(self, page: Page) -> None:
        """Scroll the profile pane to its bottom until lazy content stabilizes."""
        await page.add_style_tag(content=_HIDE_PROFILE_ASIDE_CSS)
        previous_state = await page.evaluate(_PROFILE_SCROLL_STATE_JS)
        stable_scrolls = 0
        while stable_scrolls < _STABLE_SCROLL_ROUNDS:
            await page.evaluate(_SCROLL_PROFILE_PANE_JS)
            await page.wait_for_timeout(_SCROLL_PAUSE_MS)
            current_state = await page.evaluate(_PROFILE_SCROLL_STATE_JS)
            reached_bottom = (
                current_state["scrollTop"] + current_state["viewportHeight"]
                >= current_state["pageHeight"] - 2
            )
            height_unchanged = (
                current_state["paneHeight"] <= previous_state["paneHeight"]
                and current_state["pageHeight"] <= previous_state["pageHeight"]
            )
            if reached_bottom and height_unchanged:
                stable_scrolls += 1
            else:
                stable_scrolls = 0
            previous_state = current_state

        await page.evaluate(_RESET_PROFILE_SCROLL_JS)
        await page.wait_for_timeout(250)

    async def _expand_inline_profile_sections(self, page: Page) -> dict[str, str]:
        """Click in-place Show all controls in relevant profile sections."""
        expanded_sections: dict[str, str] = {}
        for section_name in _EXPANDABLE_PROFILE_SECTIONS:
            headings = await page.locator("main h2, main h3").all()
            for heading in headings:
                heading_text = _normalized_text(await heading.inner_text())
                if _profile_section_key(heading_text) != section_name:
                    continue
                section_card = heading.locator(
                    "xpath=ancestor::*[self::section or "
                    "contains(concat(' ', normalize-space(@class), ' '), "
                    "' artdeco-card ') or "
                    "contains(concat(' ', normalize-space(@class), ' '), "
                    "' pv-profile-card ')][1]"
                )
                actions = section_card.locator("a, button, [role='button']").filter(
                    has_text=re.compile(r"^(?:show all|see all)\b", re.IGNORECASE)
                )
                for action in await actions.all():
                    href = await action.get_attribute("href")
                    if href and urlparse(urljoin(page.url, href)).path != urlparse(
                        page.url
                    ).path:
                        continue
                    profile_url = page.url
                    await action.click()
                    await page.wait_for_timeout(500)
                    if page.url != profile_url:
                        await page.wait_for_load_state(
                            "domcontentloaded", timeout=10_000
                        )
                    await self._scroll_profile_to_load(page)
                    expanded_data = _extract_profile_data(await page.content())
                    section_text = expanded_data["sections"].get(section_name, "")
                    if section_text:
                        expanded_sections[section_name] = section_text
                    if page.url != profile_url:
                        await page.go_back(wait_until="domcontentloaded")
                        await page.locator("main").first.wait_for(
                            state="visible", timeout=20_000
                        )
                        await self._scroll_profile_to_load(page)
                    break
                if section_name in expanded_sections:
                    break
        return expanded_sections

    async def _scrape_expanded_section(
        self, detail_url: str, section_name: str
    ) -> str:
        """Load a LinkedIn Show all destination and extract its matching section."""
        if self._context is None:
            raise RuntimeError("Playwright context is not available")
        page = await self._context.new_page()
        try:
            await page.goto(detail_url, wait_until="domcontentloaded")
            current_url = page.url.casefold()
            if "/login" in current_url or "/checkpoint/" in current_url:
                logger.warning("LinkedIn requires authentication for %s details", section_name)
                return ""
            await page.locator("main").first.wait_for(
                state="visible", timeout=20_000
            )
            await self._scroll_profile_to_load(page)
            detail_data = _extract_profile_data(await page.content())
            return detail_data["sections"].get(section_name, "")
        finally:
            await page.close()

    async def close(self) -> None:
        """Close browser authentication resources and stop Playwright."""
        self._results_page = None
        try:
            await self._auth_manager.close()
        finally:
            self._context = None
            if self._playwright is not None:
                await self._playwright.stop()
                self._playwright = None
        logger.info("Playwright engine closed")


def _parse_linkedin_results(html: str) -> list[SearchResult]:
    """Extract profile links and text from LinkedIn People result cards."""
    soup = BeautifulSoup(html, "html.parser")
    results: list[SearchResult] = []
    seen_urls: set[str] = set()
    for link in soup.select('a[href*="/in/"]'):
        href = urljoin(_LINKEDIN_FEED_URL, str(link.get("href", "")))
        profile_url = canonical_linkedin_profile_url(href)
        if profile_url is None or profile_url in seen_urls:
            continue

        result_card = (
            link.find_parent("li", class_="reusable-search__result-container")
            or link.find_parent(attrs={"data-chameleon-result-urn": True})
        )
        title_element = (
            result_card.select_one(".entity-result__title-text")
            if result_card is not None
            else None
        )
        title = (
            title_element.get_text(" ", strip=True)
            if title_element is not None
            else link.get_text(" ", strip=True)
        )
        if not title:
            continue
        if result_card is None:
            result_card = link.find_parent("li")
        snippet = result_card.get_text(" ", strip=True) if result_card else ""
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

    return results


async def _apply_linkedin_location_filter(page: Page, location: str) -> bool:
    """Apply a location through LinkedIn's All filters dialog."""
    all_filters = page.get_by_role("button", name="All filters")
    try:
        await all_filters.wait_for(state="visible", timeout=10_000)
    except PlaywrightTimeoutError:
        logger.warning("LinkedIn People results do not expose All filters")
        return False
    await all_filters.click()

    add_location = page.get_by_role("button", name="Add a location")
    try:
        await add_location.wait_for(state="visible", timeout=5_000)
        await add_location.click()
    except PlaywrightTimeoutError:
        logger.warning("LinkedIn All filters does not expose Add a location")
        return False

    location_input = page.locator("input[placeholder='Add a location']").last
    try:
        await location_input.wait_for(state="visible", timeout=5_000)
        await location_input.fill(location)
    except PlaywrightTimeoutError:
        logger.warning("LinkedIn location input did not open for %r", location)
        return False

    matching_suggestion = page.get_by_role(
        "option", name=re.compile(re.escape(location), re.IGNORECASE)
    )
    try:
        await matching_suggestion.first.wait_for(state="visible", timeout=8_000)
    except PlaywrightTimeoutError:
        logger.warning("No LinkedIn location suggestion matched %r", location)
        return False
    await matching_suggestion.first.click()

    show_results = page.get_by_role(
        "link", name=re.compile(r"^Show results\b", re.IGNORECASE)
    )
    try:
        await show_results.wait_for(state="visible", timeout=5_000)
        await show_results.click()
        await page.wait_for_url(
            lambda url: "geoUrn=" in url,
            timeout=15_000,
        )
    except PlaywrightTimeoutError:
        logger.warning("LinkedIn did not apply the location filter for %r", location)
        return False

    logger.info(
        "Applied LinkedIn location filter: %s (geoUrn present in results URL)",
        location,
    )
    return True


def _extract_profile_data(html: str) -> dict[str, object]:
    """Extract profile sections while removing LinkedIn navigation and promotions."""
    soup = BeautifulSoup(html, "html.parser")
    profile_main = (
        soup.select_one("main .scaffold-layout__main")
        or soup.select_one(".scaffold-layout__main")
        or soup.select_one("main")
    )
    if profile_main is None:
        raise RuntimeError("LinkedIn profile content was not available")

    for element in profile_main.select(
        "nav, footer, aside, button, dialog, [role='dialog'], script, style, "
        "[role='button'], "
        ".scaffold-layout__aside, .scaffold-layout__sidebar, .right-rail, "
        ".ad-banner-container, .ad-banner, [data-view-name*='ad']"
    ):
        if element.parent is not None:
            element.decompose()

    noise_headings = (
        "people also viewed",
        "people you may know",
        "explore premium",
        "promoted",
        "advertisement",
        "why am i seeing this ad",
    )
    for heading in list(profile_main.select("h2, h3")):
        if heading.parent is None:
            continue
        heading_text = _normalized_text(heading.get_text(" ", strip=True)).casefold()
        if any(noise in heading_text for noise in noise_headings):
            section = heading.find_parent("section")
            if section is None:
                section = heading.find_parent("div", class_="artdeco-card")
            if section is not None and section is not profile_main:
                section.decompose()

    for action in list(profile_main.select("a, button, [role='button']")):
        action_text = _normalized_text(action.get_text(" ", strip=True)).casefold()
        if action_text.startswith(("show all", "see all")):
            action.decompose()

    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    name_element = profile_main.select_one("h1")
    headline_element = profile_main.select_one(
        ".text-body-medium.break-words"
    )
    location_element = profile_main.select_one(
        ".text-body-small.inline.t-black--light.break-words, "
        ".pv-text-details__left-panel"
    )
    description_element = soup.select_one('meta[name="description"]')

    sections: dict[str, str] = {
        section_name: ""
        for section_name in _EXPANDABLE_PROFILE_SECTIONS
    }
    seen_containers: set[tuple[str, int]] = set()
    for heading in profile_main.select("h2, h3"):
        section_name = _normalized_text(heading.get_text(" ", strip=True))
        section_key_name = _profile_section_key(section_name)
        if section_key_name is None:
            continue
        container = _section_container(heading)
        if container is None:
            continue
        container_key = (section_key_name, id(container))
        if container_key in seen_containers:
            continue
        seen_containers.add(container_key)
        section_text = _normalized_text(container.get_text(" ", strip=True))
        if not section_text:
            continue
        sections[section_key_name] = _merge_section_text(
            sections.get(section_key_name, ""),
            section_text,
        )

    data: dict[str, object] = {
        "page_title": title,
        "name": (
            _normalized_text(name_element.get_text(" ", strip=True))
            if name_element is not None
            else ""
        ),
        "headline": (
            _normalized_text(headline_element.get_text(" ", strip=True))
            if headline_element is not None
            else ""
        ),
        "location": (
            _normalized_text(location_element.get_text(" ", strip=True))
            if location_element is not None
            else ""
        ),
        "description": (
            _normalized_text(str(description_element.get("content", "")))
            if description_element is not None
            else ""
        ),
        "sections": sections,
    }
    return data


def _extract_section_expansion_links(
    html: str, current_url: str
) -> dict[str, str]:
    """Find Show all destinations for expandable profile sections."""
    soup = BeautifulSoup(html, "html.parser")
    profile_main = (
        soup.select_one("main .scaffold-layout__main")
        or soup.select_one(".scaffold-layout__main")
        or soup.select_one("main")
    )
    if profile_main is None:
        return {}

    links: dict[str, str] = {}
    current_path = urlparse(current_url).path
    for heading in profile_main.select("h2, h3"):
        section_name = _profile_section_key(
            _normalized_text(heading.get_text(" ", strip=True))
        )
        if section_name not in _EXPANDABLE_PROFILE_SECTIONS:
            continue
        container = _section_container(heading)
        if container is None:
            continue
        for link in container.select("a[href]"):
            label = _normalized_text(link.get_text(" ", strip=True)).casefold()
            if not label.startswith(("show all", "see all")):
                continue
            destination = urljoin(current_url, str(link.get("href", "")))
            parsed_destination = urlparse(destination)
            if (
                parsed_destination.hostname
                and (
                    parsed_destination.hostname == "linkedin.com"
                    or parsed_destination.hostname.endswith(".linkedin.com")
                )
                and parsed_destination.path != current_path
            ):
                links.setdefault(section_name, destination)
                break
    return links


def _profile_section_key(heading: str) -> str | None:
    """Map a LinkedIn section heading, including item counts, to its key."""
    normalized_heading = heading.casefold()
    for section_name in _PROFILE_SECTION_NAMES:
        if (
            normalized_heading == section_name
            or normalized_heading.startswith(section_name + " ")
        ):
            return section_name
    return None


def _section_container(heading: Tag) -> Tag | None:
    """Find the smallest known card or section containing a heading."""
    return (
        heading.find_parent(class_="artdeco-card")
        or heading.find_parent(class_="pv-profile-card")
        or heading.find_parent("section")
    )


def _merge_section_text(existing: str, additional: str) -> str:
    """Merge section captures without repeating contained text."""
    if not existing:
        return additional
    if not additional or additional in existing:
        return existing
    if existing in additional:
        return additional
    return f"{existing}\n\n{additional}"


def _normalized_text(value: str) -> str:
    """Collapse whitespace in extracted profile text."""
    return " ".join(value.split())
