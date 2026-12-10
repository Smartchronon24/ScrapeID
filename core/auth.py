"""LinkedIn browser authentication and storage-state management."""

from pathlib import Path

from playwright.async_api import (
    Browser,
    BrowserContext,
    Error as PlaywrightError,
    Page,
    Playwright,
    TimeoutError as PlaywrightTimeoutError,
)

from config import Settings, settings
from utils.logger import get_logger

logger = get_logger(__name__)

_LOGIN_URL = "https://www.linkedin.com/login"
_FEED_URL = "https://www.linkedin.com/feed/"
_AUTH_SELECTOR = "#global-nav"
_AUTH_TIMEOUT_MS = 5 * 60 * 1000
_CREDENTIAL_AUTH_TIMEOUT_MS = 30 * 1000


class LinkedInAuthManager:
    """Load, validate, and persist the authenticated LinkedIn browser state."""

    def __init__(self, configuration: Settings = settings) -> None:
        self._settings = configuration
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None

    async def ensure_authenticated_context(
        self, playwright: Playwright
    ) -> BrowserContext:
        """Return a context with a valid LinkedIn login, prompting when needed."""
        self._playwright = playwright
        if self._context is not None:
            return self._context

        state_path = self._settings.AUTH_STATE_PATH
        if state_path.is_file() and state_path.stat().st_size > 0:
            logger.info("Found saved browser state; checking LinkedIn authentication")
            browser = await self._launch_browser(headless=self._settings.HEADLESS)
            try:
                self._context = await browser.new_context(
                    storage_state=str(state_path)
                )
            except PlaywrightError:
                logger.warning(
                    "Saved browser state could not be loaded; starting a new login"
                )
                await self._close_browser()
            else:
                if await self._is_authenticated(self._context):
                    return self._context
                logger.info("Saved browser state is not authenticated")
                await self._close_browser()
        elif state_path.exists():
            logger.warning("Saved browser state is empty; starting a new login")

        browser = await self._launch_browser(headless=False)
        self._context = await browser.new_context()
        await self._authenticate_and_save(state_path)
        return self._context

    async def close(self) -> None:
        """Close the context and browser managed by this instance."""
        await self._close_browser()
        self._playwright = None

    async def _launch_browser(self, *, headless: bool) -> Browser:
        if self._browser is not None:
            await self._close_browser()
        if self._playwright is None:
            raise RuntimeError("Playwright has not been initialized")
        self._browser = await self._playwright.chromium.launch(headless=headless)
        return self._browser

    async def _close_browser(self) -> None:
        context, self._context = self._context, None
        browser, self._browser = self._browser, None
        try:
            if context is not None:
                await context.close()
        finally:
            if browser is not None:
                await browser.close()

    async def _is_authenticated(self, context: BrowserContext) -> bool:
        page = await context.new_page()
        try:
            await page.goto(_FEED_URL, wait_until="domcontentloaded")
            return await self._wait_for_authenticated_page(page, timeout_ms=15_000)
        finally:
            await page.close()

    async def _wait_for_authenticated_page(
        self, page: Page, *, timeout_ms: int
    ) -> bool:
        try:
            await page.wait_for_function(
                "() => location.pathname.startsWith('/feed') || "
                f"Boolean(document.querySelector('{_AUTH_SELECTOR}'))",
                timeout=timeout_ms,
            )
        except PlaywrightTimeoutError:
            return False
        url = page.url.casefold()
        return (
            "/login" not in url
            and "/checkpoint/" not in url
            and "/flagship-web/login" not in url
        )

    async def _authenticate_and_save(self, state_path: Path) -> None:
        if self._context is None:
            raise RuntimeError("Browser context was not initialized")

        page = await self._context.new_page()
        try:
            await page.goto(_LOGIN_URL, wait_until="domcontentloaded")
            credentials_submitted = await self._submit_configured_credentials(page)
            timeout_ms = (
                _CREDENTIAL_AUTH_TIMEOUT_MS
                if credentials_submitted
                else _AUTH_TIMEOUT_MS
            )
            if not await self._wait_for_authenticated_page(page, timeout_ms=timeout_ms):
                if credentials_submitted:
                    logger.info(
                        "Complete any LinkedIn verification steps in the opened browser"
                    )
                    authenticated = await self._wait_for_authenticated_page(
                        page, timeout_ms=_AUTH_TIMEOUT_MS
                    )
                else:
                    authenticated = False
                if not authenticated:
                    raise TimeoutError("LinkedIn authentication was not completed")
        finally:
            await page.close()

        state_path.parent.mkdir(parents=True, exist_ok=True)
        await self._context.storage_state(path=str(state_path))
        logger.info("Saved LinkedIn browser state to %s", state_path)

        await self._context.close()
        self._context = None
        if self._browser is None:
            raise RuntimeError("Browser was closed before state restoration")
        self._context = await self._browser.new_context(storage_state=str(state_path))
        if not await self._is_authenticated(self._context):
            await self._close_browser()
            raise RuntimeError("Saved LinkedIn browser state could not be restored")

    async def _submit_configured_credentials(self, page: Page) -> bool:
        username = self._settings.LINKEDIN_USERNAME
        password = self._settings.LINKEDIN_PASSWORD
        if not username or not password:
            logger.info("No LinkedIn credentials configured; waiting for manual login")
            return False

        username_field = page.locator("#username")
        password_field = page.locator("#password")
        submit_button = page.locator('button[type="submit"]')
        if (
            await username_field.count() == 0
            or await password_field.count() == 0
            or await submit_button.count() == 0
        ):
            logger.warning("LinkedIn login form was not recognized; use manual login")
            return False

        await username_field.fill(username)
        await password_field.fill(password)
        await submit_button.click()
        logger.info("Submitted configured LinkedIn credentials")
        return True
