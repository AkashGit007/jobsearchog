"""
JD Analysis Agent
Reads job descriptions, extracts structured info, and scores match using LLM.
"""
from typing import Dict, Any, List, Optional
from datetime import datetime

from config.settings import settings
from core.llm import get_llm_client
from core.logger import get_agent_logger
from core.utils import extract_emails, clean_text, truncate_text
from database.connection import get_db_session
from database.models import ApplicationStatus
from database.repository import JobRepository, AgentActivityRepository

logger = get_agent_logger("JDAnalysisAgent")

ANALYSIS_SYSTEM_PROMPT = """You are an expert technical recruiter and job analyst.
Analyze the provided job description and return ONLY a valid JSON object with no additional text.
"""

ANALYSIS_PROMPT_TEMPLATE = """
Analyze this job description and return a JSON object with these exact fields:

Job Description:
{jd_text}

Return JSON with:
{{
  "skills_required": ["list", "of", "required", "technical", "skills"],
  "experience_required": "experience requirement as string (e.g., '0-2 years', 'Fresher')",
  "education_required": "education requirement as string",
  "location": "job location",
  "company_name": "company name if mentioned",
  "recruiter_name": "recruiter name if mentioned, else null",
  "recruiter_email": "recruiter email if mentioned, else null",
  "job_type": "Full-time / Part-time / Contract / Internship",
  "seniority_level": "Entry Level / Mid Level / Senior / Lead",
  "match_score": <integer 0-100>,
  "match_reasoning": "brief explanation of why this score was given",
  "should_apply": <true/false>,
  "key_matching_skills": ["skills", "from", "candidate", "profile", "that", "match"]
}}

Candidate Skills Profile for scoring:
{candidate_skills}

Score based on overlap between job requirements and candidate skills.
Score >= {threshold} = apply.
"""


class JDAnalysisAgent:
    """
    Analyzes job descriptions using LLM.
    Scores relevance and decides whether to apply.
    """

    def __init__(self):
        self.llm = get_llm_client()
        self.threshold = settings.match_score_threshold

    async def analyze_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        """
        Analyze a single job by ID.
        Returns analysis dict or None on failure.
        """
        async with get_db_session() as session:
            repo = JobRepository(session)
            activity_repo = AgentActivityRepository(session)

            job = await repo.get_by_id(job_id)
            if not job:
                logger.error(f"Job not found: {job_id}")
                return None

            if not job.description:
                logger.warning(f"No description for job {job_id}, skipping analysis")
                await repo.update_status(
                    job_id,
                    ApplicationStatus.SKIPPED,
                    notes="No job description available"
                )
                return None

            start_time = datetime.utcnow()

            try:
                analysis = await self._run_analysis(job.description)

                if not analysis:
                    await repo.update_status(
                        job_id,
                        ApplicationStatus.SKIPPED,
                        error_message="LLM analysis failed"
                    )
                    return None

                match_score = analysis.get("match_score", 0)
                should_apply = analysis.get("should_apply", False) and match_score >= self.threshold

                # Extract any emails found in description
                found_emails = extract_emails(job.description)
                recruiter_email = (
                    analysis.get("recruiter_email") or
                    (found_emails[0] if found_emails else None)
                )

                # Update job record
                update_data = {
                    "match_score": match_score,
                    "skills_required": analysis.get("skills_required", []),
                    "experience_required": analysis.get("experience_required"),
                    "education_required": analysis.get("education_required"),
                    "recruiter_name": analysis.get("recruiter_name"),
                    "recruiter_email": recruiter_email,
                    "job_type": analysis.get("job_type"),
                    "seniority_level": analysis.get("seniority_level"),
                    "notes": analysis.get("match_reasoning"),
                }

                if not should_apply:
                    update_data["status"] = ApplicationStatus.SKIPPED
                    update_data["notes"] = (
                        f"Score {match_score} below threshold {self.threshold}. "
                        f"{analysis.get('match_reasoning', '')}"
                    )

                await repo.update_status(job_id, job.status, **update_data)

                duration_ms = int((datetime.utcnow() - start_time).total_seconds() * 1000)

                await activity_repo.create({
                    "agent_name": "JDAnalysisAgent",
                    "activity_type": "analysis",
                    "description": f"Analyzed: {job.title} @ {job.company} | Score: {match_score}",
                    "metadata": {
                        "job_id": job_id,
                        "match_score": match_score,
                        "should_apply": should_apply,
                        "key_skills": analysis.get("key_matching_skills", []),
                    },
                    "status": "success",
                    "duration_ms": duration_ms,
                })

                log_level = "info" if should_apply else "warning"
                getattr(logger, log_level)(
                    f"Analyzed: {job.title} @ {job.company} | "
                    f"Score: {match_score}/{self.threshold} | "
                    f"Apply: {should_apply}"
                )

                return {**analysis, "should_apply": should_apply, "job_id": job_id}

            except Exception as e:
                logger.error(f"Analysis failed for job {job_id}: {e}")
                await repo.update_status(
                    job_id,
                    ApplicationStatus.FAILED,
                    error_message=str(e)
                )
                await activity_repo.create({
                    "agent_name": "JDAnalysisAgent",
                    "activity_type": "error",
                    "description": f"Analysis failed: {str(e)}",
                    "metadata": {"job_id": job_id},
                    "status": "error",
                    "error": str(e),
                })
                return None

    async def _run_analysis(self, description: str) -> Optional[Dict[str, Any]]:
        """Run LLM analysis on job description."""
        try:
            prompt = ANALYSIS_PROMPT_TEMPLATE.format(
                jd_text=truncate_text(description, 3000),
                candidate_skills=", ".join(settings.match_criteria),
                threshold=self.threshold,
            )

            result = await self.llm.complete_json(
                prompt=prompt,
                system_prompt=ANALYSIS_SYSTEM_PROMPT,
            )
            return result

        except Exception as e:
            logger.error(f"LLM analysis error: {e}")
            return None

    async def analyze_pending_jobs(self) -> Dict[str, int]:
        """Analyze all pending jobs. Returns stats dict."""
        stats = {"analyzed": 0, "will_apply": 0, "skipped": 0, "failed": 0}

        async with get_db_session() as session:
            repo = JobRepository(session)
            pending_jobs = await repo.get_pending_jobs(limit=50)

        logger.info(f"Analyzing {len(pending_jobs)} pending jobs...")

        for job in pending_jobs:
            result = await self.analyze_job(job.id)
            if result is None:
                stats["failed"] += 1
            elif result.get("should_apply"):
                stats["will_apply"] += 1
                stats["analyzed"] += 1
            else:
                stats["skipped"] += 1
                stats["analyzed"] += 1

        logger.info(f"Analysis complete: {stats}")
        return stats