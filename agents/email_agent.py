"""
Email Generation Agent + Email Application Agent
Generates personalized application emails and sends them via SMTP.
"""
import asyncio
import smtplib
from datetime import datetime
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from typing import Optional, Dict, Any

from config.settings import settings
from core.llm import get_llm_client
from core.logger import get_agent_logger
from core.utils import truncate_text
from database.connection import get_db_session
from database.models import ApplicationStatus, ApplicationMethod
from database.repository import JobRepository, ApplicationLogRepository, AgentActivityRepository

logger = get_agent_logger("EmailAgent")

EMAIL_SYSTEM_PROMPT = """You are an expert job application email writer.
Write compelling, personalized, professional job application emails.
Return ONLY valid JSON with no extra text."""

EMAIL_PROMPT_TEMPLATE = """
Write a professional job application email for this position.

JOB DETAILS:
- Job Title: {job_title}
- Company: {company}
- Key Requirements: {skills}
- Recruiter Name: {recruiter_name}

CANDIDATE PROFILE:
- Name: {candidate_name}
- Skills: {candidate_skills}
- Email: {candidate_email}
- LinkedIn: {candidate_linkedin}
- GitHub: {candidate_github}

Return JSON:
{{
  "subject": "email subject line",
  "greeting": "personalized greeting (use recruiter name if available)",
  "body": "complete professional email body (3-4 paragraphs, no placeholder text)",
  "closing": "professional closing"
}}

The email should:
- Be personalized for this specific company and role
- Highlight 2-3 most relevant skills matching the job requirements
- Mention specific technologies from the JD
- Sound genuine, not generic
- Be concise (under 250 words in body)
"""


class EmailGenerationAgent:
    """Generates personalized application emails using LLM."""

    def __init__(self):
        self.llm = get_llm_client()

    async def generate_email(self, job_id: str) -> Optional[Dict[str, Any]]:
        """Generate a tailored application email for a job."""
        async with get_db_session() as session:
            repo = JobRepository(session)
            activity_repo = AgentActivityRepository(session)

            job = await repo.get_by_id(job_id)
            if not job:
                return None

            try:
                skills_list = job.skills_required or settings.match_criteria
                skills_str = ", ".join(skills_list[:10])

                prompt = EMAIL_PROMPT_TEMPLATE.format(
                    job_title=job.title,
                    company=job.company,
                    skills=skills_str,
                    recruiter_name=job.recruiter_name or "Hiring Manager",
                    candidate_name=settings.candidate_name,
                    candidate_skills=", ".join(settings.match_criteria[:8]),
                    candidate_email=settings.candidate_email,
                    candidate_linkedin=settings.candidate_linkedin,
                    candidate_github=settings.candidate_github,
                )

                email_data = await self.llm.complete_json(
                    prompt=prompt,
                    system_prompt=EMAIL_SYSTEM_PROMPT,
                )

                await activity_repo.create({
                    "agent_name": "EmailAgent",
                    "activity_type": "email_generation",
                    "description": f"Email generated for: {job.title} @ {job.company}",
                    "metadata": {
                        "job_id": job_id,
                        "subject": email_data.get("subject"),
                    },
                    "status": "success",
                })

                logger.info(f"Email generated for {job.title} @ {job.company}")
                return email_data

            except Exception as e:
                logger.error(f"Email generation failed for {job_id}: {e}")
                await activity_repo.create({
                    "agent_name": "EmailAgent",
                    "activity_type": "error",
                    "description": f"Email generation failed: {str(e)}",
                    "metadata": {"job_id": job_id},
                    "status": "error",
                    "error": str(e),
                })
                return None

    def _build_full_email(self, email_data: Dict[str, Any]) -> str:
        """Assemble the full email body text."""
        parts = [
            email_data.get("greeting", ""),
            "",
            email_data.get("body", ""),
            "",
            email_data.get("closing", "Best regards,"),
            settings.candidate_name,
            settings.candidate_email,
            settings.candidate_phone,
            settings.candidate_linkedin,
        ]
        return "\n".join(filter(None, parts))


class EmailApplicationAgent:
    """Sends job application emails via SMTP."""

    def __init__(self):
        self.email_generator = EmailGenerationAgent()

    async def apply_via_email(self, job_id: str) -> bool:
        """
        Full email application flow:
        1. Generate email
        2. Attach optimized resume
        3. Send via SMTP
        """
        async with get_db_session() as session:
            repo = JobRepository(session)
            log_repo = ApplicationLogRepository(session)
            activity_repo = AgentActivityRepository(session)

            job = await repo.get_by_id(job_id)
            if not job:
                return False

            # Get recipient email
            recipient_email = (
                job.recruiter_email or
                job.company_email or
                job.email
            )

            if not recipient_email:
                logger.warning(f"No email found for job {job_id} ({job.company})")
                await repo.update_status(
                    job_id,
                    ApplicationStatus.FAILED,
                    error_message="No recruiter/company email found",
                    notes="Email not found - cannot apply via email",
                )
                await log_repo.create({
                    "job_id": job_id,
                    "company": job.company,
                    "job_title": job.title,
                    "job_url": job.job_url,
                    "email": None,
                    "application_method": ApplicationMethod.EMAIL,
                    "status": ApplicationStatus.FAILED,
                    "error_message": "No recruiter email found",
                    "notes": "Missing email",
                })
                return False

            try:
                # Generate email content
                email_data = await self.email_generator.generate_email(job_id)
                if not email_data:
                    raise Exception("Failed to generate email content")

                subject = email_data.get("subject", f"Application for {job.title}")
                body = self.email_generator._build_full_email(email_data)

                # Send email
                success = await self._send_email(
                    recipient=recipient_email,
                    subject=subject,
                    body=body,
                    resume_path=job.resume_path,
                )

                if success:
                    await repo.update_status(
                        job_id,
                        ApplicationStatus.APPLIED,
                        application_method=ApplicationMethod.EMAIL,
                        applied_at=datetime.utcnow(),
                        email_sent=True,
                        notes=f"Email sent to {recipient_email}",
                    )
                    await log_repo.create({
                        "job_id": job_id,
                        "company": job.company,
                        "job_title": job.title,
                        "job_url": job.job_url,
                        "email": recipient_email,
                        "application_method": ApplicationMethod.EMAIL,
                        "status": ApplicationStatus.APPLIED,
                        "notes": f"Email application sent successfully to {recipient_email}",
                    })
                    logger.info(f"Email sent to {recipient_email} for {job.title} @ {job.company}")
                    return True
                else:
                    raise Exception("SMTP send failed")

            except Exception as e:
                logger.error(f"Email application failed for {job_id}: {e}")
                await repo.update_status(
                    job_id,
                    ApplicationStatus.FAILED,
                    error_message=str(e),
                )
                await log_repo.create({
                    "job_id": job_id,
                    "company": job.company,
                    "job_title": job.title,
                    "job_url": job.job_url,
                    "email": recipient_email,
                    "application_method": ApplicationMethod.EMAIL,
                    "status": ApplicationStatus.FAILED,
                    "error_message": str(e),
                })
                return False

    async def _send_email(
        self,
        recipient: str,
        subject: str,
        body: str,
        resume_path: Optional[str] = None,
    ) -> bool:
        """Send email via Gmail SMTP."""
        try:
            msg = MIMEMultipart()
            msg["From"] = settings.gmail_address
            msg["To"] = recipient
            msg["Subject"] = subject
            msg.attach(MIMEText(body, "plain"))

            # Attach resume if available
            if resume_path and Path(resume_path).exists():
                with open(resume_path, "rb") as f:
                    attachment = MIMEApplication(f.read(), _subtype="pdf")
                    attachment.add_header(
                        "Content-Disposition",
                        "attachment",
                        filename=Path(resume_path).name,
                    )
                    msg.attach(attachment)

            # Send via SMTP in thread (blocking)
            loop = asyncio.get_event_loop()
            await loop.run_in_executor(
                None,
                self._smtp_send,
                recipient,
                msg,
            )
            return True

        except Exception as e:
            logger.error(f"SMTP error: {e}")
            return False

    def _smtp_send(self, recipient: str, msg: MIMEMultipart) -> None:
        """Blocking SMTP send (run in executor)."""
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port) as server:
            server.starttls()
            server.login(settings.gmail_address, settings.gmail_app_password)
            server.sendmail(settings.gmail_address, recipient, msg.as_string())
            logger.debug(f"SMTP: email delivered to {recipient}")