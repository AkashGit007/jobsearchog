"""
Job Search Agent
Logs into LinkedIn, searches for AI/ML jobs, and stores discovered jobs.
Uses Playwright for browser automation with human-like behavior.

Fixes applied in this version:
- Cookie-based session reuse — avoids fresh login every 5 minutes
- headless=False — bypasses LinkedIn's headless browser detection
- playwright-stealth 2.x Stealth class applied correctly
- fill() used instead of _js_fill() for credentials (more human-like)
- _js_fill() kept as fallback only
- wait_for_selector with "attached" state before filling
- URL poll loop after submit to handle JS redirects
- Jobs stored to DB inside run_search_cycle (not just counted)
- fetch_job_details called per job before storing
- Duplicate check before DB insert
- Debug screenshots saved on every login failure
- channel="chrome" removed — uses bundled Chromium (no system Chrome needed)
- All exceptions caught and logged, never crash the scheduler
"""

import asyncio
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

from playwright.async_api import (
    Browser,
    BrowserContext,
    Page,
    TimeoutError as PlaywrightTimeoutError,
    async_playwright,
)

from config.settings import settings
from core.logger import get_agent_logger
from core.utils import clean_text, generate_job_id, human_delay
from database.connection import get_db_session
from database.models import ApplicationMethod, ApplicationStatus
from database.repository import AgentActivityRepository, JobRepository

# playwright-stealth 2.x uses Stealth class, not stealth_async
try:
    from playwright_stealth import Stealth
    STEALTH_AVAILABLE = True
except ImportError:
    STEALTH_AVAILABLE = False

logger = get_agent_logger("JobSearchAgent")

# Cookies saved here after first successful login and reused every cycle
COOKIES_PATH = Path("linkedin_session.json")


class JobSearchAgent:
    """
    Autonomous LinkedIn job search agent.

    Usage (called by JobApplicationScheduler):
        agent = JobSearchAgent()
        await agent.start()
        count = await agent.run_search_cycle()
        await agent.stop()
    """

    LINKEDIN_LOGIN_URL = "https://www.linkedin.com/login"
    LINKEDIN_JOBS_URL  = "https://www.linkedin.com/jobs/search/"

    def __init__(self):
        self.browser:  Optional[Browser]        = None
        self.context:  Optional[BrowserContext] = None
        self.page:     Optional[Page]           = None
        self.is_logged_in  = False
        self.session_start = None

    # ── Browser lifecycle ─────────────────────────────────────────────────────

    async def start(self) -> None:
        """Launch Playwright browser with stealth settings."""
        playwright = await async_playwright().start()

        self.browser = await playwright.chromium.launch(
            # No channel="chrome" — use bundled Chromium so no system Chrome needed
            headless=False,          # headless=True is detected and blocked by LinkedIn
            slow_mo=80,              # slight delay between actions — more human-like
            args=[
                "--no-sandbox",
                "--disable-setuid-sandbox",
                "--disable-blink-features=AutomationControlled",
                "--disable-dev-shm-usage",
                "--start-maximized",
                "--disable-extensions",
            ],
        )

        self.context = await self.browser.new_context(
            viewport={"width": 1366, "height": 768},
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/125.0.0.0 Safari/537.36"
            ),
            locale="en-US",
            timezone_id="Asia/Kolkata",
            geolocation={"latitude": 12.9716, "longitude": 77.5946},  # Bangalore
            permissions=["geolocation"],
        )

        # Core stealth patches — hide all automation signals
        await self.context.add_init_script("""
            // Remove webdriver flag
            Object.defineProperty(navigator, 'webdriver', { get: () => undefined });

            // Realistic plugin list
            Object.defineProperty(navigator, 'plugins', {
                get: () => [
                    { name: 'Chrome PDF Plugin',  filename: 'internal-pdf-viewer' },
                    { name: 'Chrome PDF Viewer',  filename: 'mhjfbmdgcfjbbpaeojofohoefgiehjai' },
                    { name: 'Native Client',      filename: 'internal-nacl-plugin' },
                ]
            });

            // Realistic languages
            Object.defineProperty(navigator, 'languages', {
                get: () => ['en-US', 'en', 'hi']
            });

            // Make chrome object look real
            window.chrome = {
                runtime: {
                    connect: () => {},
                    sendMessage: () => {},
                },
            };

            // Realistic screen dimensions
            Object.defineProperty(screen, 'availWidth',  { get: () => 1366 });
            Object.defineProperty(screen, 'availHeight', { get: () => 728  });
        """)

        self.page = await self.context.new_page()

        # Apply playwright-stealth 2.x if available
        if STEALTH_AVAILABLE:
            try:
                stealth = Stealth()
                await stealth.apply_stealth_async(self.page)
                logger.info("playwright-stealth 2.x applied successfully")
            except Exception as e:
                logger.warning("playwright-stealth apply failed: %s", e)
        else:
            logger.warning("playwright-stealth not installed — run: pip install playwright-stealth")

        self.session_start = datetime.utcnow()
        logger.info("Browser initialized")

    async def stop(self) -> None:
        """Close browser and release all resources."""
        try:
            if self.page and not self.page.is_closed():
                await self.page.close()
        except Exception:
            pass
        try:
            if self.context:
                await self.context.close()
        except Exception:
            pass
        try:
            if self.browser:
                await self.browser.close()
        except Exception:
            pass
        logger.info("Browser closed")

    # ── Cookie session management ─────────────────────────────────────────────

    async def _save_cookies(self) -> None:
        """Save LinkedIn session cookies to disk after successful login."""
        try:
            cookies = await self.context.cookies()
            COOKIES_PATH.write_text(json.dumps(cookies, indent=2))
            logger.info("LinkedIn session cookies saved to %s", COOKIES_PATH)
        except Exception as e:
            logger.warning("Failed to save cookies: %s", e)

    async def _load_cookies(self) -> bool:
        """
        Load saved session cookies into the browser.
        Returns True if cookies were loaded and session is still valid.
        """
        if not COOKIES_PATH.exists():
            return False
        try:
            cookies = json.loads(COOKIES_PATH.read_text())
            await self.context.add_cookies(cookies)
            logger.info("Loaded %d cookies from %s", len(cookies), COOKIES_PATH)
            return True
        except Exception as e:
            logger.warning("Failed to load cookies: %s — will do fresh login", e)
            return False

    # ── Helpers ───────────────────────────────────────────────────────────────

    async def _js_fill(self, selector: str, value: str) -> None:
        """
        Fill an input via JavaScript.
        Used as fallback when element is hidden and .fill() raises.
        """
        await self.page.evaluate(
            """([sel, val]) => {
                const el = document.querySelector(sel);
                if (!el) return;
                const setter = Object.getOwnPropertyDescriptor(
                    window.HTMLInputElement.prototype, 'value'
                ).set;
                setter.call(el, val);
                el.dispatchEvent(new Event('input',  { bubbles: true }));
                el.dispatchEvent(new Event('change', { bubbles: true }));
            }""",
            [selector, value],
        )

    async def _screenshot(self, name: str) -> None:
        """Save a debug screenshot — only called on failures."""
        try:
            path = f"{name}.png"
            await self.page.screenshot(path=path, full_page=True)
            logger.info("Debug screenshot saved → %s", path)
        except Exception:
            pass

    # ── Login ─────────────────────────────────────────────────────────────────

    async def login(self) -> bool:
        """
        Login to LinkedIn.

        Strategy:
        1. Try cookie-based login (no credentials, no bot detection risk).
        2. If cookies are missing or expired, do fresh credential login
           and save new cookies for next cycle.
        """
        if self.is_logged_in:
            return True

        # ── Step 1: Cookie-based login ────────────────────────────────────────
        if await self._load_cookies():
            logger.info("Trying cookie-based login...")
            try:
                await self.page.goto(
                    "https://www.linkedin.com/feed/",
                    wait_until="domcontentloaded",
                    timeout=30_000,
                )
                await human_delay(2, 4)
                url = self.page.url
                if any(p in url for p in ("/feed", "/mynetwork", "/jobs")):
                    self.is_logged_in = True
                    logger.info("Cookie-based login successful — no credentials needed")
                    return True
                else:
                    logger.info("Cookies expired (landed on %s) — doing fresh login", url)
                    COOKIES_PATH.unlink(missing_ok=True)
            except Exception as e:
                logger.warning("Cookie login attempt failed: %s", e)

        # ── Step 2: Fresh credential login ───────────────────────────────────
        logger.info("Starting fresh credential login...")
        try:
            await self.page.goto(
                self.LINKEDIN_LOGIN_URL,
                wait_until="domcontentloaded",
                timeout=60_000,
            )
            await human_delay(3, 5)   # let LinkedIn JS initialise the form

            # ── Locate fields ─────────────────────────────────────────────────
            username_sel = (
                'input[autocomplete="username"], '
                'input[name="session_key"], '
                'input[id="username"], '
                'input[type="email"]'
            )
            password_sel = (
                'input[autocomplete="current-password"], '
                'input[name="session_password"], '
                'input[id="password"], '
                'input[type="password"]'
            )

            username_loc = self.page.locator(username_sel).first
            password_loc = self.page.locator(password_sel).first

            # Wait for the form to be in the DOM
            try:
                await username_loc.wait_for(state="attached", timeout=20_000)
            except PlaywrightTimeoutError:
                await self._screenshot("login_form_not_found")
                logger.error("Login form not found in DOM — screenshot saved")
                return False

            # ── Fill email ────────────────────────────────────────────────────
            try:
                await username_loc.scroll_into_view_if_needed()
                await username_loc.click(force=True)
                await human_delay(0.3, 0.7)
                await username_loc.fill(settings.linkedin_email)
            except Exception:
                logger.debug("Normal fill failed for email — using JS fallback")
                await self._js_fill(username_sel, settings.linkedin_email)

            await human_delay(0.8, 1.5)

            # ── Fill password ─────────────────────────────────────────────────
            try:
                await password_loc.scroll_into_view_if_needed()
                await password_loc.click(force=True)
                await human_delay(0.3, 0.7)
                await password_loc.fill(settings.linkedin_password)
            except Exception:
                logger.debug("Normal fill failed for password — using JS fallback")
                await self._js_fill(password_sel, settings.linkedin_password)

            await human_delay(0.8, 1.5)

            # ── Submit ────────────────────────────────────────────────────────
            await self.page.locator('button[type="submit"]').click()
            await self.page.wait_for_load_state("domcontentloaded", timeout=30_000)

            # Poll URL for up to 15 s — JS redirects take time
            for _ in range(30):
                url = self.page.url
                if any(p in url for p in ("/feed", "/mynetwork", "/jobs")):
                    self.is_logged_in = True
                    await self._save_cookies()   # save for next cycle
                    logger.info("LinkedIn login successful — session saved")
                    return True
                if "checkpoint" in url or "challenge" in url:
                    await self._screenshot("linkedin_checkpoint")
                    logger.warning(
                        "LinkedIn security checkpoint / 2FA detected. "
                        "Open a browser, log in manually once to clear it, "
                        "then delete linkedin_session.json and restart."
                    )
                    return False
                await asyncio.sleep(0.5)

            await self._screenshot("login_failed")
            logger.error(
                "Login failed — still on %s after submit. "
                "Check login_failed.png — wrong credentials?",
                self.page.url,
            )
            return False

        except Exception as e:
            logger.exception("Login error: %s", e)
            return False

    # ── Job search ────────────────────────────────────────────────────────────

    async def search_jobs(self, keyword: str) -> List[Dict[str, Any]]:
        """Search LinkedIn for jobs matching keyword. Returns list of job dicts."""
        jobs = []
        params = {
            "keywords": keyword,
            "location": settings.preferred_location,
            "f_TPR":  "r86400",   # posted in last 24 hours
            "f_E":    "1,2",      # entry level + associate
            "sortBy": "DD",       # newest first
        }
        if settings.prefer_easy_apply:
            params["f_LF"] = "f_AL"

        url = f"{self.LINKEDIN_JOBS_URL}?{urlencode(params)}"

        try:
            logger.info("Searching '%s'...", keyword)
            await self.page.goto(url, wait_until="domcontentloaded", timeout=30_000)
            await human_delay(3, 5)

            # Scroll to trigger lazy-loaded cards
            for _ in range(3):
                await self.page.keyboard.press("End")
                await human_delay(1.5, 3)

            job_cards = await self.page.query_selector_all(
                "div.job-search-card, li.jobs-search-results__list-item"
            )
            logger.info("Found %d job cards for '%s'", len(job_cards), keyword)

            for card in job_cards[:20]:   # cap at 20 per keyword
                try:
                    job_data = await self._extract_job_card(card)
                    if job_data:
                        jobs.append(job_data)
                except Exception as e:
                    logger.debug("Card extraction error: %s", e)

        except PlaywrightTimeoutError:
            logger.warning("Timeout searching '%s' — skipping", keyword)
        except Exception as e:
            logger.error("Search error for '%s': %s", keyword, e)

        return jobs

    async def _extract_job_card(self, card) -> Optional[Dict[str, Any]]:
        """Extract structured job data from a LinkedIn job card element."""
        try:
            title_el = await card.query_selector(
                "h3.base-search-card__title, a.job-card-list__title"
            )
            title = clean_text(await title_el.inner_text()) if title_el else None

            company_el = await card.query_selector(
                "h4.base-search-card__subtitle, a.job-card-container__company-name"
            )
            company = clean_text(await company_el.inner_text()) if company_el else None

            location_el = await card.query_selector(
                "span.job-search-card__location, "
                "span.job-card-container__metadata-item"
            )
            location = clean_text(await location_el.inner_text()) if location_el else None

            link_el = await card.query_selector(
                "a.base-card__full-link, a.job-card-list__title"
            )
            job_url = await link_el.get_attribute("href") if link_el else None
            if job_url and not job_url.startswith("http"):
                job_url = f"https://www.linkedin.com{job_url}"

            linkedin_id = None
            if job_url:
                match = re.search(r"/jobs/view/(\d+)", job_url)
                if match:
                    linkedin_id = match.group(1)

            is_easy_apply = bool(
                await card.query_selector("span.job-search-card__easy-apply-label")
            )

            posted_at = None
            time_el = await card.query_selector("time")
            if time_el:
                dt_attr = await time_el.get_attribute("datetime")
                if dt_attr:
                    try:
                        posted_at = datetime.fromisoformat(dt_attr.replace("Z", "+00:00"))
                    except Exception:
                        pass

            # Skip cards with missing essential fields
            if not title or not company or not job_url:
                return None

            job_id = generate_job_id(linkedin_id=linkedin_id, url=job_url)

            return {
                "id":                 job_id,
                "linkedin_id":        linkedin_id,
                "title":              title,
                "company":            company,
                "location":           location or settings.preferred_location,
                "job_url":            job_url.split("?")[0],   # strip tracking params
                "is_easy_apply":      is_easy_apply,
                "posted_at":          posted_at,
                "application_method": (
                    ApplicationMethod.EASY_APPLY
                    if is_easy_apply
                    else ApplicationMethod.UNKNOWN
                ),
                "status":             ApplicationStatus.PENDING,
                "discovered_at":      datetime.utcnow(),
            }

        except Exception as e:
            logger.debug("Card extraction error: %s", e)
            return None

    # ── Job details ───────────────────────────────────────────────────────────

    async def fetch_job_details(self, job_url: str) -> Dict[str, Any]:
        """
        Visit the job page and scrape full description + apply URL.
        Called once per job before storing to DB.
        """
        details: Dict[str, Any] = {
            "description":     "",
            "recruiter_email": None,
            "apply_url":       None,
        }
        try:
            await self.page.goto(job_url, wait_until="domcontentloaded", timeout=30_000)
            await human_delay(2, 4)

            desc_el = await self.page.query_selector(
                "div.show-more-less-html__markup, div.jobs-description__content"
            )
            if desc_el:
                details["description"] = clean_text(await desc_el.inner_text())

            apply_btn = await self.page.query_selector(
                "button.jobs-apply-button, a.jobs-apply-button"
            )
            if apply_btn:
                href = await apply_btn.get_attribute("href")
                if href:
                    details["apply_url"] = href

            # External apply link
            ext = await self.page.query_selector(
                "a[data-tracking-control-name='public_jobs_apply-link-offsite_sign-up-modal']"
            )
            if ext:
                details["apply_url"] = await ext.get_attribute("href")
                details["is_external"] = True

        except Exception as e:
            logger.warning("Failed to fetch job details for %s: %s", job_url, e)

        return details

    # ── Search cycle ──────────────────────────────────────────────────────────

    async def run_search_cycle(self) -> int:
        """
        Full cycle:
          1. Login (cookie-based or credentials)
          2. Search all keywords from settings
          3. Deduplicate results
          4. Fetch full details for each new job
          5. Store to database
          6. Return count of new jobs stored

        This method manages its own DB session internally.
        """
        # ── Login ─────────────────────────────────────────────────────────────
        if not self.is_logged_in:
            success = await self.login()
            if not success:
                logger.error("Cannot run search — login failed")
                return 0

        # ── Search all keywords ───────────────────────────────────────────────
        all_jobs: List[Dict[str, Any]] = []

        for keyword in settings.search_keywords:
            try:
                jobs = await self.search_jobs(keyword)
                all_jobs.extend(jobs)
                await human_delay(3, 7)   # polite delay between keyword searches
            except Exception as e:
                logger.error("Error searching keyword '%s': %s", keyword, e)

        # ── Deduplicate by job_id ─────────────────────────────────────────────
        seen: set = set()
        unique_jobs: List[Dict[str, Any]] = []
        for job in all_jobs:
            if job["id"] not in seen:
                seen.add(job["id"])
                unique_jobs.append(job)

        logger.info(
            "Search complete: %d total, %d unique across %d keywords",
            len(all_jobs), len(unique_jobs), len(settings.search_keywords),
        )

        if not unique_jobs:
            return 0

        # ── Store to database ─────────────────────────────────────────────────
        new_jobs_count = 0

        async with get_db_session() as session:
            repo          = JobRepository(session)
            activity_repo = AgentActivityRepository(session)

            for job_data in unique_jobs:
                try:
                    # Skip if already in DB
                    existing = await repo.get_by_id(job_data["id"])
                    if existing:
                        logger.debug(
                            "Duplicate skipped: %s @ %s",
                            job_data["title"], job_data["company"],
                        )
                        continue

                    # Fetch full job description before storing
                    details = await self.fetch_job_details(job_data["job_url"])
                    job_data.update({
                        "description":     details.get("description", ""),
                        "apply_url":       details.get("apply_url"),
                        "recruiter_email": details.get("recruiter_email"),
                    })

                    await repo.create(job_data)
                    new_jobs_count += 1
                    logger.info(
                        "Stored: %s @ %s", job_data["title"], job_data["company"]
                    )
                    await human_delay(0.5, 1.5)   # don't hammer the DB

                except Exception as e:
                    logger.error(
                        "Failed to store job %s: %s", job_data.get("title", "?"), e
                    )

            # Log agent activity
            try:
                await activity_repo.create({
                    "agent_name":    "JobSearchAgent",
                    "activity_type": "search",
                    "description":   f"Cycle complete: {new_jobs_count} new jobs stored",
                    "metadata": {
                        "keywords_searched": len(settings.search_keywords),
                        "total_found":       len(all_jobs),
                        "unique_found":      len(unique_jobs),
                        "new_stored":        new_jobs_count,
                    },
                    "status": "success",
                })
            except Exception as e:
                logger.warning("Failed to log agent activity: %s", e)

        logger.info("run_search_cycle complete — %d new jobs stored", new_jobs_count)
        return new_jobs_count