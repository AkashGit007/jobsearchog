"""
Database Repository Layer
CRUD operations for all models.
"""
from datetime import datetime, date
from typing import List, Optional, Dict, Any
from sqlalchemy import select, update, func, and_, or_, desc
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from database.models import (
    Job, ApplicationLog, AgentActivity, DailyReport,
    ApplicationStatus, ApplicationMethod, AgentActivityType
)
from core.logger import get_logger

logger = get_logger(__name__)


class JobRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def create(self, job_data: Dict[str, Any]) -> Job:
        job = Job(**job_data)
        self.session.add(job)
        await self.session.flush()
        return job

    async def get_by_id(self, job_id: str) -> Optional[Job]:
        result = await self.session.execute(
            select(Job).where(Job.id == job_id)
        )
        return result.scalar_one_or_none()

    async def get_by_linkedin_id(self, linkedin_id: str) -> Optional[Job]:
        result = await self.session.execute(
            select(Job).where(Job.linkedin_id == linkedin_id)
        )
        return result.scalar_one_or_none()

    async def exists(self, job_id: str) -> bool:
        result = await self.session.execute(
            select(func.count()).where(Job.id == job_id)
        )
        return result.scalar() > 0

    async def get_pending_jobs(self, limit: int = 50) -> List[Job]:
        result = await self.session.execute(
            select(Job)
            .where(
                and_(
                    Job.status == ApplicationStatus.PENDING,
                    Job.retry_count < 3
                )
            )
            .order_by(desc(Job.match_score))
            .limit(limit)
        )
        return list(result.scalars().all())

    async def get_all_jobs(
        self,
        status: Optional[ApplicationStatus] = None,
        limit: int = 100,
        offset: int = 0
    ) -> List[Job]:
        query = select(Job).order_by(desc(Job.discovered_at))
        if status:
            query = query.where(Job.status == status)
        query = query.limit(limit).offset(offset)
        result = await self.session.execute(query)
        return list(result.scalars().all())

    async def get_jobs_for_report(self, report_date: date) -> List[Job]:
        start = datetime.combine(report_date, datetime.min.time())
        end = datetime.combine(report_date, datetime.max.time())
        result = await self.session.execute(
            select(Job).where(
                and_(
                    Job.discovered_at >= start,
                    Job.discovered_at <= end
                )
            ).order_by(Job.discovered_at)
        )
        return list(result.scalars().all())

    async def update_status(
        self,
        job_id: str,
        status: ApplicationStatus,
        **kwargs
    ) -> None:
        update_data = {"status": status, "updated_at": datetime.utcnow(), **kwargs}
        await self.session.execute(
            update(Job).where(Job.id == job_id).values(**update_data)
        )

    async def increment_retry(self, job_id: str) -> None:
        job = await self.get_by_id(job_id)
        if job:
            job.retry_count += 1
            job.status = ApplicationStatus.RETRY
            job.updated_at = datetime.utcnow()

    async def get_stats(self) -> Dict[str, int]:
        result = await self.session.execute(
            select(Job.status, func.count(Job.id))
            .group_by(Job.status)
        )
        stats = {row[0]: row[1] for row in result.all()}
        return {
            "total": sum(stats.values()),
            "pending": stats.get(ApplicationStatus.PENDING, 0),
            "applied": stats.get(ApplicationStatus.APPLIED, 0),
            "skipped": stats.get(ApplicationStatus.SKIPPED, 0),
            "failed": stats.get(ApplicationStatus.FAILED, 0),
            "duplicate": stats.get(ApplicationStatus.DUPLICATE, 0),
        }

    async def get_today_stats(self) -> Dict[str, int]:
        today_start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
        result = await self.session.execute(
            select(Job.status, func.count(Job.id))
            .where(Job.discovered_at >= today_start)
            .group_by(Job.status)
        )
        stats = {row[0]: row[1] for row in result.all()}
        return {
            "total": sum(stats.values()),
            "applied": stats.get(ApplicationStatus.APPLIED, 0),
            "skipped": stats.get(ApplicationStatus.SKIPPED, 0),
            "failed": stats.get(ApplicationStatus.FAILED, 0),
        }


class ApplicationLogRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def create(self, log_data: Dict[str, Any]) -> ApplicationLog:
        log = ApplicationLog(**log_data)
        self.session.add(log)
        await self.session.flush()
        return log

    async def get_by_job(self, job_id: str) -> List[ApplicationLog]:
        result = await self.session.execute(
            select(ApplicationLog)
            .where(ApplicationLog.job_id == job_id)
            .order_by(desc(ApplicationLog.timestamp))
        )
        return list(result.scalars().all())

    async def get_recent(self, limit: int = 50) -> List[ApplicationLog]:
        result = await self.session.execute(
            select(ApplicationLog)
            .order_by(desc(ApplicationLog.timestamp))
            .limit(limit)
        )
        return list(result.scalars().all())


class AgentActivityRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def create(self, activity_data: Dict[str, Any]) -> AgentActivity:
        activity = AgentActivity(**activity_data)
        self.session.add(activity)
        await self.session.flush()
        return activity

    async def get_recent(self, limit: int = 100) -> List[AgentActivity]:
        result = await self.session.execute(
            select(AgentActivity)
            .order_by(desc(AgentActivity.timestamp))
            .limit(limit)
        )
        return list(result.scalars().all())

    async def get_by_agent(self, agent_name: str, limit: int = 50) -> List[AgentActivity]:
        result = await self.session.execute(
            select(AgentActivity)
            .where(AgentActivity.agent_name == agent_name)
            .order_by(desc(AgentActivity.timestamp))
            .limit(limit)
        )
        return list(result.scalars().all())


class DailyReportRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def create_or_update(self, report_data: Dict[str, Any]) -> DailyReport:
        report_date = report_data.get("report_date")
        result = await self.session.execute(
            select(DailyReport).where(DailyReport.report_date == report_date)
        )
        existing = result.scalar_one_or_none()
        if existing:
            for key, value in report_data.items():
                setattr(existing, key, value)
            return existing
        report = DailyReport(**report_data)
        self.session.add(report)
        await self.session.flush()
        return report

    async def get_all(self) -> List[DailyReport]:
        result = await self.session.execute(
            select(DailyReport).order_by(desc(DailyReport.report_date))
        )
        return list(result.scalars().all())