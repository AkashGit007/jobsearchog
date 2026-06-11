"""
Logging Agent - Stores every job application attempt with full context.
"""

import logging
import traceback
from datetime import datetime
from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update

from database.models import ApplicationLog, ApplicationStatus, Job
from config.settings import settings

logger = logging.getLogger(__name__)


class LoggingAgent:
    """
    Agent responsible for recording all job application activity to the database.
    Tracks applied, skipped, failed, and duplicate statuses.
    """

    def __init__(self, db_session: AsyncSession):
        self.db = db_session

    async def log_application(
        self,
        job_id: str,
        company: str,
        job_title: str,
        job_url: str,
        application_method: str,
        status: ApplicationStatus,
        email: Optional[str] = None,
        error_message: Optional[str] = None,
        notes: Optional[str] = None,
    ) -> ApplicationLog:
        """
        Log a single application attempt to the database.

        Args:
            job_id: Unique identifier for the job
            company: Company name
            job_title: Job title/position
            job_url: Direct URL to job posting
            application_method: 'easy_apply' | 'external' | 'email'
            status: ApplicationStatus enum value
            email: Recruiter/HR email if available
            error_message: Error details if status == FAILED
            notes: Human-readable summary of what happened

        Returns:
            The created ApplicationLog record
        """
        try:
            log_entry = ApplicationLog(
                job_id=job_id,
                company=company,
                job_title=job_title,
                job_url=job_url,
                email=email,
                application_method=application_method,
                status=status,
                timestamp=datetime.utcnow(),
                error_message=error_message,
                notes=notes,
            )
            self.db.add(log_entry)
            await self.db.commit()
            await self.db.refresh(log_entry)

            log_level = logging.INFO if status != ApplicationStatus.FAILED else logging.WARNING
            logging.log(
                log_level,
                f"[{status.value.upper()}] {company} | {job_title} | {application_method} | {notes or ''}",
            )
            return log_entry

        except Exception as e:
            await self.db.rollback()
            logger.error(f"Failed to log application for job {job_id}: {e}")
            logger.error(traceback.format_exc())
            raise

    async def log_applied(
        self,
        job_id: str,
        company: str,
        job_title: str,
        job_url: str,
        application_method: str,
        email: Optional[str] = None,
        notes: Optional[str] = None,
    ) -> ApplicationLog:
        """Shortcut: log a successful application."""
        return await self.log_application(
            job_id=job_id,
            company=company,
            job_title=job_title,
            job_url=job_url,
            application_method=application_method,
            status=ApplicationStatus.APPLIED,
            email=email,
            notes=notes or "Application submitted successfully",
        )

    async def log_skipped(
        self,
        job_id: str,
        company: str,
        job_title: str,
        job_url: str,
        reason: str,
    ) -> ApplicationLog:
        """Shortcut: log a skipped job (low match score, etc.)."""
        return await self.log_application(
            job_id=job_id,
            company=company,
            job_title=job_title,
            job_url=job_url,
            application_method="none",
            status=ApplicationStatus.SKIPPED,
            notes=reason,
        )

    async def log_failed(
        self,
        job_id: str,
        company: str,
        job_title: str,
        job_url: str,
        application_method: str,
        error_message: str,
        email: Optional[str] = None,
        notes: Optional[str] = None,
    ) -> ApplicationLog:
        """Shortcut: log a failed application attempt."""
        return await self.log_application(
            job_id=job_id,
            company=company,
            job_title=job_title,
            job_url=job_url,
            application_method=application_method,
            status=ApplicationStatus.FAILED,
            email=email,
            error_message=error_message,
            notes=notes or "Application failed",
        )

    async def log_duplicate(
        self,
        job_id: str,
        company: str,
        job_title: str,
        job_url: str,
    ) -> ApplicationLog:
        """Shortcut: log a duplicate job (already applied)."""
        return await self.log_application(
            job_id=job_id,
            company=company,
            job_title=job_title,
            job_url=job_url,
            application_method="none",
            status=ApplicationStatus.DUPLICATE,
            notes="Already applied to this job previously",
        )

    async def update_retry_status(
        self,
        log_id: int,
        new_status: ApplicationStatus,
        notes: Optional[str] = None,
        error_message: Optional[str] = None,
    ) -> None:
        """Update an existing log entry after a retry attempt."""
        try:
            stmt = (
                update(ApplicationLog)
                .where(ApplicationLog.id == log_id)
                .values(
                    status=new_status,
                    timestamp=datetime.utcnow(),
                    notes=notes,
                    error_message=error_message,
                )
            )
            await self.db.execute(stmt)
            await self.db.commit()
        except Exception as e:
            await self.db.rollback()
            logger.error(f"Failed to update log entry {log_id}: {e}")
            raise

    async def is_duplicate(self, job_id: str) -> bool:
        """Check if a job has already been applied to or logged."""
        result = await self.db.execute(
            select(ApplicationLog).where(
                ApplicationLog.job_id == job_id,
                ApplicationLog.status.in_([
                    ApplicationStatus.APPLIED,
                    ApplicationStatus.DUPLICATE,
                ]),
            )
        )
        return result.scalars().first() is not None

    async def get_today_stats(self) -> dict:
        """Get application statistics for today."""
        today = datetime.utcnow().date()
        result = await self.db.execute(
            select(ApplicationLog).where(
                ApplicationLog.timestamp >= datetime.combine(today, datetime.min.time())
            )
        )
        logs = result.scalars().all()

        stats = {
            "total_scanned": len(logs),
            "applied": sum(1 for l in logs if l.status == ApplicationStatus.APPLIED),
            "skipped": sum(1 for l in logs if l.status == ApplicationStatus.SKIPPED),
            "failed": sum(1 for l in logs if l.status == ApplicationStatus.FAILED),
            "duplicate": sum(1 for l in logs if l.status == ApplicationStatus.DUPLICATE),
        }
        stats["success_rate"] = (
            round(stats["applied"] / max(stats["total_scanned"], 1) * 100, 2)
        )
        return stats