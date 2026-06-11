"""
FastAPI Dashboard — Live monitoring for the Job Application Agent.
"""

# ── Windows event loop fix — MUST be before all other imports ─────────────────
import sys
import asyncio
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
# ─────────────────────────────────────────────────────────────────────────────

print(">>> DASHBOARD MAIN IMPORTED <<<")

import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Depends, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, desc

from config.settings import settings
from database.session import get_db, init_db
from database.models import ApplicationLog, ApplicationStatus, Job, AgentActivity
from agents.logging_agent import LoggingAgent
from agents.reporting_agent import ReportingAgent
from dashboard.schemas import (
    JobListResponse,
    ApplicationLogResponse,
    StatsResponse,
    AgentActivityResponse,
)
from job_scheduler import JobApplicationScheduler

logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

print("CREATING SCHEDULER")
_scheduler = JobApplicationScheduler()
print("SCHEDULER CREATED:", type(_scheduler))


@asynccontextmanager
async def lifespan(app: FastAPI):
    print(">>> LIFESPAN STARTED <<<")

    try:
        await init_db()
        logger.info("Database initialised.")
    except Exception as exc:
        logger.critical("DB init failed: %s", exc, exc_info=True)
        raise

    print(">>> CALLING SCHEDULER <<<")
    try:
        _scheduler.start()
        logger.info("Scheduler started: %s", _scheduler._scheduler_started)
    except Exception as exc:
        logger.critical("Scheduler start failed: %s", exc, exc_info=True)
        raise

    print(">>> LIFESPAN YIELD — APP IS RUNNING <<<")
    yield

    print(">>> LIFESPAN STOPPED <<<")
    try:
        _scheduler.stop()
    except Exception as exc:
        logger.error("Scheduler stop error: %s", exc, exc_info=True)


app = FastAPI(
    title="AI Job Application Agent",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ... rest of your routes unchanged



# ── Stats ─────────────────────────────────────────────────────────────────────

@app.get("/api/stats", response_model=StatsResponse, tags=["Dashboard"])
async def get_stats(db: AsyncSession = Depends(get_db)):
    """Overall application statistics for today."""
    logging_agent = LoggingAgent(db)
    stats = await logging_agent.get_today_stats()
    return stats


# ── Live / All Jobs ───────────────────────────────────────────────────────────

@app.get("/api/jobs", tags=["Jobs"])
async def list_jobs(
    status: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
):
    """List all discovered jobs with optional status filter."""
    query = select(Job).order_by(desc(Job.discovered_at)).limit(limit).offset(offset)
    if status:
        try:
            status_enum = ApplicationStatus(status.lower())
            query = query.where(Job.status == status_enum)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"Invalid status: {status}")

    result = await db.execute(query)
    jobs = result.scalars().all()

    return {
        "total": len(jobs),
        "jobs": [
            {
                "id": j.id,
                "title": j.title,
                "company": j.company,
                "location": j.location,
                "url": j.url,
                "match_score": j.match_score,
                "status": j.status.value if j.status else None,
                "apply_method": j.apply_method,
                "discovered_at": j.discovered_at,
                "is_easy_apply": j.is_easy_apply,
            }
            for j in jobs
        ],
    }


@app.get("/api/jobs/live", tags=["Jobs"])
async def live_jobs(db: AsyncSession = Depends(get_db)):
    """Jobs currently pending application."""
    return await list_jobs(status="pending", limit=50, offset=0, db=db)


@app.get("/api/jobs/applied", tags=["Jobs"])
async def applied_jobs(db: AsyncSession = Depends(get_db)):
    """Jobs that have been successfully applied to."""
    return await list_jobs(status="applied", limit=100, offset=0, db=db)


@app.get("/api/jobs/failed", tags=["Jobs"])
async def failed_jobs(db: AsyncSession = Depends(get_db)):
    """Jobs where application failed."""
    return await list_jobs(status="failed", limit=100, offset=0, db=db)


# ── Application Logs ──────────────────────────────────────────────────────────

@app.get("/api/logs", tags=["Logs"])
async def get_logs(
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    status: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    """Paginated application logs."""
    query = (
        select(ApplicationLog)
        .order_by(desc(ApplicationLog.timestamp))
        .limit(limit)
        .offset(offset)
    )
    if status:
        try:
            query = query.where(ApplicationLog.status == ApplicationStatus(status.lower()))
        except ValueError:
            raise HTTPException(status_code=400, detail=f"Invalid status: {status}")

    result = await db.execute(query)
    logs = result.scalars().all()

    return {
        "total": len(logs),
        "logs": [
            {
                "id": l.id,
                "job_id": l.job_id,
                "company": l.company,
                "job_title": l.job_title,
                "job_url": l.job_url,
                "email": l.email,
                "method": l.application_method,
                "status": l.status.value,
                "timestamp": l.timestamp,
                "error": l.error_message,
                "notes": l.notes,
            }
            for l in logs
        ],
    }


@app.get("/api/agent-activity", tags=["Logs"])
async def get_agent_activity(
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
):
    """Recent agent activity heartbeats."""
    result = await db.execute(
        select(AgentActivity)
        .order_by(desc(AgentActivity.timestamp))
        .limit(limit)
    )
    activity = result.scalars().all()
    return [
        {
            "agent": a.agent_name,
            "action": a.action,
            "details": a.details,
            "timestamp": a.timestamp,
            "success": a.success,
        }
        for a in activity
    ]


# ── Reports ───────────────────────────────────────────────────────────────────

@app.get("/api/reports", tags=["Reports"])
async def list_reports(db: AsyncSession = Depends(get_db)):
    """List all available daily reports."""
    reporter = ReportingAgent(db)
    dates = await reporter.get_all_report_dates()
    return {"reports": dates}


@app.get("/api/reports/{date_str}/download", tags=["Reports"])
async def download_report(date_str: str, db: AsyncSession = Depends(get_db)):
    """Download a specific daily CSV report."""
    reporter = ReportingAgent(db)
    path = await reporter.get_report_path(date_str)
    if not path:
        raise HTTPException(status_code=404, detail=f"Report for {date_str} not found")
    return FileResponse(
        path=path,
        filename=f"job_report_{date_str}.csv",
        media_type="text/csv",
    )


@app.post("/api/reports/generate", tags=["Reports"])
async def trigger_report(db: AsyncSession = Depends(get_db)):
    """Manually trigger report generation for today."""
    reporter = ReportingAgent(db)
    path = await reporter.generate_daily_report()
    return {"message": "Report generated", "path": path}


# ── Health ────────────────────────────────────────────────────────────────────

@app.get("/health", tags=["System"])
async def health():
    return {"status": "ok", "timestamp": datetime.utcnow().isoformat()}


# ── Dashboard UI ──────────────────────────────────────────────────────────────

@app.get("/", response_class=HTMLResponse, include_in_schema=False)
async def dashboard_ui():
    """Serve the built-in dashboard HTML."""
    html_path = Path(__file__).parent / "index.html"
    if html_path.exists():
        return HTMLResponse(html_path.read_text())
    return HTMLResponse("<h1>AI Job Agent Dashboard</h1><p>Frontend not built yet.</p>")

@app.get("/debug/scheduler", tags=["System"])
async def debug_scheduler():
    jobs = []
    try:
        jobs = [
            {
                "id": j.id,
                "name": j.name,
                "next_run": str(j.next_run_time),
                "trigger": str(j.trigger),
            }
            for j in _scheduler.scheduler.get_jobs()
        ]
    except Exception as e:
        return {"error": str(e), "scheduler_started": _scheduler._scheduler_started}

    return {
        "scheduler_started": _scheduler._scheduler_started,
        "cycle_running": _scheduler._cycle_running,
        "job_count": len(jobs),
        "jobs": jobs,
    }