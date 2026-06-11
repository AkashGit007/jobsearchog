"""
Application Agent
Orchestrates the complete application process.
Handles Easy Apply, External website, and Email application methods.
"""
import asyncio
from datetime import datetime
from typing import Optional, Dict, Any
from pathlib import Path

from playwright.async_api import (
    async_playwright,
    Page,
    Browser,
    BrowserContext,
    TimeoutError as PlaywrightTimeoutError,
)

from config.settings import settings
from core.logger import get_agent_logger
from core.utils import human_delay
from database.connection import get_db_session
from database.models import ApplicationStatus, ApplicationMethod
from database.repository import JobRepository, ApplicationLogRepository, AgentActivityRepository
from agents.resume_agent import ResumeOptimizationAgent
from agents.email_agent import EmailApplicationAgent

logger = get_agent_logger("ApplicationAgent")

# Common screening question answers
SCREENING_ANSWERS = {
    "years of experience": "0",
    "experience with python": "1",
    "are you authorized": "Yes",
    "require sponsorship": "No",
    "willing to relocate": "Yes",
    "work in office": "Yes",
    "notice period": "Immediately",
    "expected salary": "As per company norms",
    "current location": settings.candidate_location,
}


class ApplicationAgent:
    """
    Master application orchestrator.
    Decides method and executes application.
    """

    def __init__(self):
        self.resume_agent = ResumeOptimizationAgent()
        self.email_agent = EmailApplicationAgent()
        self.browser: Optional[Browser] = None
        self.context: Optional[BrowserContext] = None
        self.page: Optional[Page] = None

    async def start_browser(self) -> None:
        playwright = await async_playwright().start()
        self.browser = await playwright.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        self.context = await self.browser.new_context(
            viewport={"width": 1366, "height": 768},
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
            ),
        )
        self.page = await self.context.new_page()

    async def stop_browser(self) -> None:
        if self.page:
            await self.page.close()
        if self.context:
            await self.context.close()
        if self.browser:
            await self.browser.close()

    async def apply_to_job(self, job_id: str) -> bool:
        """
        Main application flow:
        1. Optimize resume
        2. Determine application method
        3. Execute application
        """
        async with get_db_session() as session:
            repo = JobRepository(session)
            log_repo = ApplicationLogRepository(session)
            activity_repo = AgentActivityRepository(session)

            job = await repo.get_by_id(job_id)
            if not job:
                logger.error(f"Job not found: {job_id}")
                return False

            # Skip if already applied or too many retries
            if job.status == ApplicationStatus.APPLIED:
                logger.info(f"Already applied to {job.title} @ {job.company}")
                await repo.update_status(job_id, ApplicationStatus.DUPLICATE)
                return False

            if job.retry_count >= settings.max_retry_attempts:
                logger.warning(f"Max retries exceeded for {job.title} @ {job.company}")
                await repo.update_status(job_id, ApplicationStatus.FAILED)
                return False

            logger.info(f"Applying to: {job.title} @ {job.company} [{job.application_method}]")
            start_time = datetime.utcnow()

        # Step 1: Optimize resume (outside session to avoid long-held connection)
        resume_path = await self.resume_agent.optimize_resume(job_id)

        # Step 2: Execute application by method
        success = False

        async with get_db_session() as session:
            repo = JobRepository(session)
            job = await repo.get_by_id(job_id)

        if job.application_method == ApplicationMethod.EASY_APPLY:
            success = await self._easy_apply(job_id)
        elif job.application_method == ApplicationMethod.EMAIL:
            success = await self.email_agent.apply_via_email(job_id)
        else:
            # Try Easy Apply first, fall back to external, then email
            if job.is_easy_apply:
                success = await self._easy_apply(job_id)
            elif job.apply_url:
                success = await self._external_apply(job_id)
            elif job.recruiter_email or job.company_email:
                success = await self.email_agent.apply_via_email(job_id)
            else:
                async with get_db_session() as session:
                    repo = JobRepository(session)
                    await repo.update_status(
                        job_id,
                        ApplicationStatus.SKIPPED,
                        notes="No application method available",
                    )
                logger.warning(f"No application method for {job_id}")

        async with get_db_session() as session:
            activity_repo = AgentActivityRepository(session)
            duration_ms = int((datetime.utcnow() - start_time).total_seconds() * 1000)
            await activity_repo.create({
                "agent_name": "ApplicationAgent",
                "activity_type": "application",
                "description": f"{'✓' if success else '✗'} {job.title} @ {job.company}",
                "metadata": {
                    "job_id": job_id,
                    "method": str(job.application_method),
                    "success": success,
                },
                "status": "success" if success else "failed",
                "duration_ms": duration_ms,
            })

        return success

    async def _easy_apply(self, job_id: str) -> bool:
        """LinkedIn Easy Apply automation."""
        async with get_db_session() as session:
            repo = JobRepository(session)
            log_repo = ApplicationLogRepository(session)
            job = await repo.get_by_id(job_id)

        try:
            if not self.page:
                await self.start_browser()

            await self.page.goto(job.job_url, wait_until="domcontentloaded")
            await human_delay(2, 4)

            # Click Easy Apply button
            apply_btn = await self.page.query_selector(
                "button.jobs-apply-button[aria-label*='Easy Apply']"
            )
            if not apply_btn:
                logger.warning(f"Easy Apply button not found for {job_id}")
                # Try to detect if it's actually external
                ext_btn = await self.page.query_selector("button.jobs-apply-button")
                if ext_btn:
                    href = await ext_btn.get_attribute("href") or ""
                    if href:
                        async with get_db_session() as s:
                            await JobRepository(s).update_status(
                                job_id,
                                job.status,
                                application_method=ApplicationMethod.EXTERNAL,
                                apply_url=href,
                            )
                        return await self._external_apply(job_id)
                return False

            await apply_btn.click()
            await human_delay(2, 3)

            # Handle multi-step Easy Apply form
            for step in range(10):  # Max 10 steps
                # Fill contact info if present
                await self._fill_contact_fields()

                # Fill screening questions
                await self._fill_screening_questions()

                # Upload resume if requested
                await self._handle_resume_upload(job.resume_path)

                await human_delay(1, 2)

                # Try to advance
                next_btn = await self.page.query_selector(
                    "button[aria-label='Continue to next step'], "
                    "button[aria-label='Review your application'], "
                    "button[aria-label='Submit application']"
                )
                if not next_btn:
                    break

                btn_text = await next_btn.inner_text()
                await next_btn.click()
                await human_delay(1.5, 3)

                if "Submit" in btn_text:
                    logger.info(f"Easy Apply submitted: {job.title} @ {job.company}")
                    break

            # Check for success confirmation
            success_el = await self.page.query_selector(
                "h3[class*='post-apply-timeline__header']"
            )

            if success_el or step > 0:
                async with get_db_session() as session:
                    repo = JobRepository(session)
                    log_repo = ApplicationLogRepository(session)
                    await repo.update_status(
                        job_id,
                        ApplicationStatus.APPLIED,
                        application_method=ApplicationMethod.EASY_APPLY,
                        applied_at=datetime.utcnow(),
                        notes="Easy Apply submitted successfully",
                    )
                    await log_repo.create({
                        "job_id": job_id,
                        "company": job.company,
                        "job_title": job.title,
                        "job_url": job.job_url,
                        "application_method": ApplicationMethod.EASY_APPLY,
                        "status": ApplicationStatus.APPLIED,
                        "notes": "Easy Apply Success",
                    })
                return True

        except PlaywrightTimeoutError as e:
            logger.error(f"Easy Apply timeout for {job_id}: {e}")
        except Exception as e:
            logger.error(f"Easy Apply error for {job_id}: {e}")

        async with get_db_session() as session:
            repo = JobRepository(session)
            await repo.increment_retry(job_id)
        return False

    async def _external_apply(self, job_id: str) -> bool:
        """Apply via external company website."""
        async with get_db_session() as session:
            repo = JobRepository(session)
            log_repo = ApplicationLogRepository(session)
            job = await repo.get_by_id(job_id)

        apply_url = job.apply_url or job.job_url

        try:
            if not self.page:
                await self.start_browser()

            await self.page.goto(apply_url, wait_until="domcontentloaded")
            await human_delay(3, 5)

            # Fill common form fields
            await self._fill_external_form(job.resume_path)

            async with get_db_session() as session:
                repo = JobRepository(session)
                log_repo = ApplicationLogRepository(session)
                await repo.update_status(
                    job_id,
                    ApplicationStatus.APPLIED,
                    application_method=ApplicationMethod.EXTERNAL,
                    applied_at=datetime.utcnow(),
                    notes=f"External apply attempted at: {apply_url}",
                )
                await log_repo.create({
                    "job_id": job_id,
                    "company": job.company,
                    "job_title": job.title,
                    "job_url": job.job_url,
                    "application_method": ApplicationMethod.EXTERNAL,
                    "status": ApplicationStatus.APPLIED,
                    "notes": f"External apply: {apply_url}",
                })
            return True

        except Exception as e:
            logger.error(f"External apply error for {job_id}: {e}")
            async with get_db_session() as session:
                repo = JobRepository(session)
                await repo.increment_retry(job_id)
            return False

    async def _fill_contact_fields(self) -> None:
        """Fill standard contact information fields."""
        field_map = {
            "input[id*='name'], input[placeholder*='name' i]": settings.candidate_name,
            "input[id*='email'], input[placeholder*='email' i]": settings.candidate_email,
            "input[id*='phone'], input[placeholder*='phone' i]": settings.candidate_phone,
            "input[id*='city'], input[placeholder*='city' i]": settings.candidate_location,
        }
        for selector, value in field_map.items():
            try:
                el = await self.page.query_selector(selector)
                if el:
                    existing = await el.input_value()
                    if not existing:
                        await el.fill(value)
                        await human_delay(0.2, 0.5)
            except Exception:
                pass

    async def _fill_screening_questions(self) -> None:
        """Answer common screening/additional questions."""
        try:
            selects = await self.page.query_selector_all("select[id*='question']")
            for select_el in selects:
                options = await select_el.query_selector_all("option")
                if options:
                    # Select first non-empty option
                    for opt in options[1:]:
                        val = await opt.get_attribute("value")
                        if val:
                            await select_el.select_option(val)
                            break

            # Text inputs for screening
            inputs = await self.page.query_selector_all(
                "input[id*='question'], textarea[id*='question']"
            )
            for inp in inputs:
                label_for = await inp.get_attribute("id")
                label_el = await self.page.query_selector(f"label[for='{label_for}']")
                label_text = (await label_el.inner_text()).lower() if label_el else ""

                for keyword, answer in SCREENING_ANSWERS.items():
                    if keyword in label_text:
                        await inp.fill(answer)
                        break
                else:
                    # Default fallback
                    inp_type = await inp.get_attribute("type") or "text"
                    if inp_type == "number":
                        await inp.fill("0")
                    else:
                        current = await inp.input_value()
                        if not current:
                            await inp.fill("Yes")

        except Exception as e:
            logger.debug(f"Screening question fill error: {e}")

    async def _handle_resume_upload(self, resume_path: Optional[str]) -> None:
        """Upload resume file if upload button is present."""
        try:
            upload_btn = await self.page.query_selector("input[type='file']")
            if upload_btn and resume_path and Path(resume_path).exists():
                await upload_btn.set_input_files(resume_path)
                await human_delay(1, 2)
                logger.debug("Resume uploaded")
        except Exception as e:
            logger.debug(f"Resume upload error: {e}")

    async def _fill_external_form(self, resume_path: Optional[str]) -> None:
        """Fill external company application forms."""
        await self._fill_contact_fields()
        await self._fill_screening_questions()
        await self._handle_resume_upload(resume_path)

        # Try to submit
        submit_btn = await self.page.query_selector(
            "button[type='submit'], input[type='submit'], button:has-text('Apply'), button:has-text('Submit')"
        )
        if submit_btn:
            await submit_btn.click()
            await human_delay(2, 4)

    async def process_approved_jobs(self) -> Dict[str, int]:
        """Process all jobs that passed analysis (score >= threshold)."""
        stats = {"applied": 0, "failed": 0, "skipped": 0}

        async with get_db_session() as session:
            repo = JobRepository(session)
            # Get jobs with good scores that are still pending
            from sqlalchemy import select, and_
            from database.models import Job
            result = await session.execute(
                select(Job).where(
                    and_(
                        Job.status == ApplicationStatus.PENDING,
                        Job.match_score >= settings.match_score_threshold,
                        Job.retry_count < settings.max_retry_attempts,
                    )
                )
            )
            jobs_to_apply = list(result.scalars().all())

        logger.info(f"Processing {len(jobs_to_apply)} approved jobs...")

        try:
            await self.start_browser()
            for job in jobs_to_apply:
                try:
                    success = await self.apply_to_job(job.id)
                    if success:
                        stats["applied"] += 1
                    else:
                        stats["failed"] += 1
                    await human_delay(5, 15)  # Respect rate limits
                except Exception as e:
                    logger.error(f"Error applying to job {job.id}: {e}")
                    stats["failed"] += 1
        finally:
            await self.stop_browser()

        logger.info(f"Application cycle complete: {stats}")
        return stats