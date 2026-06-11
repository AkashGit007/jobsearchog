"""Pydantic response schemas for the FastAPI dashboard."""

from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel


class StatsResponse(BaseModel):
    total_scanned: int
    applied: int
    skipped: int
    failed: int
    duplicate: int
    success_rate: float


class JobListResponse(BaseModel):
    id: str
    title: str
    company: str
    location: Optional[str]
    url: str
    match_score: float
    status: Optional[str]
    apply_method: Optional[str]
    discovered_at: Optional[datetime]
    is_easy_apply: bool


class ApplicationLogResponse(BaseModel):
    id: int
    job_id: str
    company: Optional[str]
    job_title: Optional[str]
    job_url: Optional[str]
    email: Optional[str]
    method: Optional[str]
    status: str
    timestamp: datetime
    error: Optional[str]
    notes: Optional[str]


class AgentActivityResponse(BaseModel):
    agent: str
    action: str
    details: Optional[str]
    timestamp: datetime
    success: bool