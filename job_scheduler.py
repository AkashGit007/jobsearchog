"""
job_scheduler.py
Orchestrates all agents on a time-based schedule.

Schedule:
  • 08:00 AM → 01:00 PM  : Job search + apply cycle every 5 minutes
  • 01:00 PM exactly      : Generate daily CSV report
"""

import asyncio
import logging
import traceback
from datetime import datetime

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from config.settings import settings
from database.session import AsyncSessionLocal, init_db
from agents.job_search_agent import JobSearchAgent
from agents.jd_analysis_agent import JDAnalysisAgent
from agents.resume_agent import ResumeOptimizationAgent
from agents.email_agent import EmailGenerationAgent
from agents.application_agent import ApplicationAgent
from agents.logging_agent import LoggingAgent
from agents.reporting_agent import ReportingAgent
from database.models import ApplicationStatus, Job
from sqlalchemy import select

logger = logging.getLogger(__name__)


class JobApplicationScheduler:
    """
    Central scheduler that wires all agents together.

    Lifecycle (must be called in this order):
        scheduler = JobApplicationScheduler()
        scheduler.start()   # inside FastAPI lifespan, after event loop is live
        ...
        scheduler.stop()    # inside FastAPI lifespan, after yield
    """

    def __init__(self):
        # Defer AsyncIOScheduler creation until start() is called,
        # so it binds to the already-running event loop (required on Windows).
        self._scheduler_instance = None
        self._scheduler_started = False   # True after scheduler.start() succeeds
        self._cycle_running = False       # True while _run_application_cycle runs

    # ── Scheduler property (lazy, loop-safe) ─────────────────────────────────

    @property
    def scheduler(self) -> AsyncIOScheduler:
        """
        Create AsyncIOScheduler on first access.
        By the time this is called (inside start()), the event loop is
        already running, so get_event_loop() returns the correct loop.
        """
        if self._scheduler_instance is None:
            self._scheduler_instance = AsyncIOScheduler(
                timezone="Asia/Kolkata",
                event_loop=asyncio.get_event_loop(),
            )
        return self._scheduler_instance

    # ── Setup ─────────────────────────────────────────────────────────────────

    def setup(self):
        """Register all scheduled jobs. Called once inside start()."""
        self.scheduler.add_job(
            self._run_application_cycle,
            trigger=IntervalTrigger(minutes=settings.search_interval_minutes),
            id="application_cycle",
            name="Job Search & Apply Cycle",
            replace_existing=True,
            misfire_grace_time=60,
            coalesce=True,
            max_instances=1,
        )
        self.scheduler.add_job(
            self._run_daily_report,
            trigger=CronTrigger(
                hour=settings.scheduler_end_hour,
                minute=0,
                timezone="Asia/Kolkata",
            ),
            id="daily_report",
            name="Daily CSV Report",
            replace_existing=True,
        )
        logger.info(
            "Jobs registered: %s",
            [job.id for job in self.scheduler.get_jobs()],
        )

    # ── Startup / Shutdown ────────────────────────────────────────────────────

    def start(self):
        """Start APScheduler. Must be called from inside FastAPI lifespan."""
        print(">>> START METHOD CALLED <<<")
        logger.info("JobApplicationScheduler.start() called")

        if self._scheduler_started:
            logger.warning("Already running — ignoring duplicate start().")
            return

        self.setup()
        print(">>> JOBS REGISTERED <<<")

        self.scheduler.start()

        self._scheduler_started = True
        print(">>> APSCHEDULER STARTED <<<")
        logger.info(
            "APScheduler running. Jobs: %s",
            [j.id for j in self.scheduler.get_jobs()],
        )

    def stop(self):
        """Shutdown APScheduler. Called from FastAPI lifespan after yield."""
        logger.info("JobApplicationScheduler.stop() called")
        if self._scheduler_started:
            self.scheduler.shutdown(wait=False)
            self._scheduler_started = False
            logger.info("APScheduler shut down.")
        else:
            logger.warning("stop() called but scheduler was never started.")

    # ── Helpers ───────────────────────────────────────────────────────────────

    async def _is_within_active_hours(self) -> bool:
        """Return True only between 08:00 and 13:00 IST."""
        now = datetime.now()
        return settings.scheduler_start_hour <= now.hour < settings.scheduler_end_hour

    # ── Main cycle ────────────────────────────────────────────────────────────

    async def _run_application_cycle(self):
        """
        Full cycle:
          1. JobSearchAgent logs into LinkedIn, searches all keywords,
             stores new jobs to DB (handles its own session internally).
          2. Scheduler picks up PENDING jobs from DB and runs the
             analyse → resume → apply → log pipeline on each one.
        """
        logger.info("Scheduler cycle triggered")

        if not await self._is_within_active_hours():
            logger.debug("Outside active hours — skipping cycle.")
            return

        if self._cycle_running:
            logger.warning("Previous cycle still running — skipping this tick.")
            return

        self._cycle_running = True
        cycle_start = datetime.utcnow()
        logger.info("=== Application Cycle Started @ %s ===", cycle_start.strftime("%H:%M:%S"))

        # ── Step 1: Search LinkedIn and store new jobs ────────────────────────
        search_agent = JobSearchAgent()   # no db arg — agent manages its own session
        try:
            await search_agent.start()    # launches Playwright browser
            new_jobs_count = await search_agent.run_search_cycle()
            logger.info("Search cycle complete: %d new jobs stored", new_jobs_count)
        except Exception as e:
            logger.critical("Job search crashed: %s", e)
            logger.critical(traceback.format_exc())
        finally:
            await search_agent.stop()     # always close browser

        # ── Step 2: Process all PENDING jobs from the database ────────────────
        try:
            async with AsyncSessionLocal() as db:
                # Fetch all jobs with PENDING status
                result = await db.execute(
                    select(Job).where(Job.status == ApplicationStatus.PENDING)
                )
                pending_jobs = result.scalars().all()
                logger.info("Found %d pending jobs to process", len(pending_jobs))

                if not pending_jobs:
                    return

                logging_agent = LoggingAgent(db)
                jd_agent = JDAnalysisAgent(db)
                resume_agent = ResumeOptimizationAgent()
                email_agent = EmailGenerationAgent()
                app_agent = ApplicationAgent(db)

                for job in pending_jobs:
                    try:
                        await self._process_single_job(
                            job=job,
                            db=db,
                            logging_agent=logging_agent,
                            jd_agent=jd_agent,
                            resume_agent=resume_agent,
                            email_agent=email_agent,
                            app_agent=app_agent,
                        )
                    except Exception as e:
                        logger.error("Error processing job %s: %s", job.id, e)
                        logger.error(traceback.format_exc())
                        await logging_agent.log_failed(
                            job_id=job.id,
                            company=job.company,
                            job_title=job.title,
                            job_url=job.url,
                            application_method="unknown",
                            error_message=str(e),
                            notes="Unexpected error during processing",
                        )

        except Exception as e:
            logger.critical("Processing cycle crashed: %s", e)
            logger.critical(traceback.format_exc())
        finally:
            self._cycle_running = False
            elapsed = (datetime.utcnow() - cycle_start).total_seconds()
            logger.info("=== Application Cycle Finished in %.1fs ===", elapsed)

    # ── Single job pipeline ───────────────────────────────────────────────────

    async def _process_single_job(
        self,
        job,
        db,
        logging_agent: LoggingAgent,
        jd_agent: JDAnalysisAgent,
        resume_agent: ResumeOptimizationAgent,
        email_agent: EmailGenerationAgent,
        app_agent: ApplicationAgent,
    ):
        """End-to-end pipeline for one job: duplicate check → score → resume → apply → log."""

        # 1. Duplicate check
        if await logging_agent.is_duplicate(job.id):
            await logging_agent.log_duplicate(
                job_id=job.id,
                company=job.company,
                job_title=job.title,
                job_url=job.url,
            )
            return

        # 2. Analyse JD and get match score
        analysis = await jd_agent.analyze(job)
        match_score = analysis.get("match_score", 0)

        if match_score < settings.match_score_threshold:
            await logging_agent.log_skipped(
                job_id=job.id,
                company=job.company,
                job_title=job.title,
                job_url=job.url,
                reason=f"Match score {match_score} below threshold {settings.match_score_threshold}",
            )
            return

        # 3. Optimise resume for this job
        optimized_resume_path = await resume_agent.optimize(
            job_description=job.description,
            master_resume_path=settings.resume_path,
            job_title=job.title,
        )

        # 4. Apply
        success = await app_agent.apply_to_job(
            job_id=job.id,
            optimized_resume_path=optimized_resume_path,
        )

        method = analysis.get("apply_method", job.apply_method or "unknown")

        # 5. Log result
        if success:
            await logging_agent.log_applied(
                job_id=job.id,
                company=job.company,
                job_title=job.title,
                job_url=job.url,
                application_method=method,
                email=job.recruiter_email,
                notes=f"Match score: {match_score}. Applied via {method}.",
            )
        else:
            await logging_agent.log_failed(
                job_id=job.id,
                company=job.company,
                job_title=job.title,
                job_url=job.url,
                application_method=method,
                error_message="Application returned failure",
                email=job.recruiter_email,
            )

    # ── Daily report ──────────────────────────────────────────────────────────

    async def _run_daily_report(self):
        """Generate the end-of-day CSV report."""
        logger.info("Generating daily report...")
        try:
            async with AsyncSessionLocal() as db:
                reporter = ReportingAgent(db)
                path = await reporter.generate_daily_report()
                logger.info("Daily report saved to: %s", path)
        except Exception as e:
            logger.error("Failed to generate daily report: %s", e)
            logger.error(traceback.format_exc())