"""
Database Models — SQLAlchemy async ORM definitions.
"""

import enum
from datetime import datetime
from typing import Optional
from datetime import datetime, date
from sqlalchemy import Column, String, Integer, Date, DateTime, Text
from enum import Enum

from sqlalchemy import (
    Column,
    DateTime,
    Enum,
    Float,
    Integer,
    String,
    Text,
    Boolean,
    JSON,
)
from sqlalchemy.orm import DeclarativeBase


class ApplicationMethod(str, Enum):
    EASY_APPLY = "easy_apply"
    DIRECT_EMAIL = "direct_email"
    COMPANY_SITE = "company_site"


class Base(DeclarativeBase):
    pass


class ApplicationStatus(str, enum.Enum):
    PENDING = "pending"
    APPLIED = "applied"
    SKIPPED = "skipped"
    FAILED = "failed"
    DUPLICATE = "duplicate"


class Job(Base):
    """Raw job postings discovered by the Job Search Agent."""

    __tablename__ = "jobs"

    id = Column(String, primary_key=True, index=True)  # LinkedIn job ID
    title = Column(String, nullable=False)
    company = Column(String, nullable=False)
    location = Column(String)
    description = Column(Text)
    url = Column(String, nullable=False)
    apply_method = Column(String)  # easy_apply | external | email
    recruiter_email = Column(String)
    posted_at = Column(DateTime)
    discovered_at = Column(DateTime, default=datetime.utcnow)
    match_score = Column(Float, default=0.0)
    required_skills = Column(JSON)
    experience_required = Column(String)
    education_required = Column(String)
    status = Column(
        Enum(ApplicationStatus),
        default=ApplicationStatus.PENDING,
        nullable=False,
    )
    retry_count = Column(Integer, default=0)
    is_easy_apply = Column(Boolean, default=False)
    raw_jd = Column(Text)


class ApplicationLog(Base):
    """Complete audit trail of every application attempt."""

    __tablename__ = "application_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    job_id = Column(String, index=True, nullable=False)
    company = Column(String)
    job_title = Column(String)
    job_url = Column(String)
    email = Column(String)
    application_method = Column(String)
    status = Column(Enum(ApplicationStatus), nullable=False)
    timestamp = Column(DateTime, default=datetime.utcnow, nullable=False)
    error_message = Column(Text)
    notes = Column(Text)


class AgentActivity(Base):
    """Heartbeat and activity logs for each agent run."""

    __tablename__ = "agent_activity"

    id = Column(Integer, primary_key=True, autoincrement=True)
    agent_name = Column(String, nullable=False)
    action = Column(String, nullable=False)
    details = Column(Text)
    timestamp = Column(DateTime, default=datetime.utcnow, nullable=False)
    success = Column(Boolean, default=True)


class DailyReport(Base):
    __tablename__ = "daily_reports"

    id = Column(String, primary_key=True)

    report_date = Column(Date, unique=True, nullable=False)

    total_jobs = Column(Integer, default=0)
    applied_jobs = Column(Integer, default=0)
    skipped_jobs = Column(Integer, default=0)
    failed_jobs = Column(Integer, default=0)

    summary = Column(Text, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(
        DateTime,
        default=datetime.utcnow,
        onupdate=datetime.utcnow
    )

class AgentActivityType(str, Enum):
    JOB_DISCOVERY = "job_discovery"
    JD_ANALYSIS = "jd_analysis"
    RESUME_OPTIMIZATION = "resume_optimization"
    APPLICATION = "application"
    EMAIL_GENERATION = "email_generation"
    REPORTING = "reporting"
    SYSTEM = "system"