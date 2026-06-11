"""
Resume Optimization Agent
Tailors master resume to job descriptions using LLM.
Generates ATS-optimized PDF resumes.
"""
import os
from datetime import datetime
from pathlib import Path
from typing import Optional, Dict, Any

from config.settings import settings
from core.llm import get_llm_client
from core.logger import get_agent_logger
from core.utils import sanitize_filename, truncate_text
from database.connection import get_db_session
from database.repository import JobRepository, AgentActivityRepository

logger = get_agent_logger("ResumeAgent")

RESUME_SYSTEM_PROMPT = """You are an expert resume writer and ATS optimization specialist.
Your task is to tailor a resume specifically for a job description.
Return ONLY valid JSON with the optimized resume content. No extra text."""

RESUME_PROMPT_TEMPLATE = """
Tailor this resume for the following job description.

JOB TITLE: {job_title}
COMPANY: {company}

JOB DESCRIPTION:
{job_description}

MASTER RESUME:
{master_resume}

Return JSON:
{{
  "name": "candidate full name",
  "contact": {{
    "email": "email",
    "phone": "phone",
    "location": "location",
    "linkedin": "linkedin url",
    "github": "github url"
  }},
  "summary": "2-3 sentence tailored professional summary highlighting fit for this specific role",
  "skills": {{
    "primary": ["most relevant skills first - reordered for this job"],
    "secondary": ["other relevant skills"]
  }},
  "experience": [
    {{
      "title": "Job Title",
      "company": "Company",
      "duration": "Start - End",
      "highlights": ["bullet point 1", "bullet point 2"]
    }}
  ],
  "projects": [
    {{
      "name": "Project Name",
      "description": "Rewritten to emphasize relevance to this job",
      "tech": ["technologies used"]
    }}
  ],
  "education": [
    {{
      "degree": "Degree",
      "institution": "Institution",
      "year": "Year",
      "gpa": "GPA if notable"
    }}
  ],
  "certifications": ["relevant certifications"],
  "ats_keywords": ["keywords extracted from JD to include"]
}}
"""


class ResumeOptimizationAgent:
    """
    Generates tailored, ATS-optimized resumes as PDFs.
    """

    def __init__(self):
        self.llm = get_llm_client()
        self.master_resume_path = Path(settings.resumes_dir) / "master" / "master_resume.txt"
        self.output_dir = Path(settings.resumes_dir) / "optimized"
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self._master_resume_content: Optional[str] = None

    def _load_master_resume(self) -> str:
        """Load master resume from file."""
        if self._master_resume_content:
            return self._master_resume_content

        if self.master_resume_path.exists():
            self._master_resume_content = self.master_resume_path.read_text(encoding="utf-8")
            return self._master_resume_content

        # Generate placeholder if no master resume exists
        logger.warning("No master resume found, using placeholder")
        placeholder = self._generate_placeholder_resume()
        self.master_resume_path.parent.mkdir(parents=True, exist_ok=True)
        self.master_resume_path.write_text(placeholder, encoding="utf-8")
        self._master_resume_content = placeholder
        return placeholder

    def _generate_placeholder_resume(self) -> str:
        return f"""
NAME: {settings.candidate_name}
EMAIL: {settings.candidate_email}
PHONE: {settings.candidate_phone}
LOCATION: {settings.candidate_location}
LINKEDIN: {settings.candidate_linkedin}
GITHUB: {settings.candidate_github}

SUMMARY:
A passionate AI/ML engineer with expertise in Python, Machine Learning, and
Generative AI. Strong foundation in Deep Learning, NLP, and MLOps practices.
Eager to contribute to cutting-edge AI projects.

SKILLS:
- Languages: Python, SQL, JavaScript
- ML/AI: TensorFlow, PyTorch, Scikit-learn, Hugging Face, LangChain
- Generative AI: OpenAI API, Anthropic Claude, LLM fine-tuning, RAG
- Frameworks: FastAPI, Django, Flask
- Databases: PostgreSQL, MongoDB, Redis, Pinecone, ChromaDB
- MLOps: Docker, MLflow, Weights & Biases, GitHub Actions
- NLP: BERT, GPT, Transformers, spaCy, NLTK
- Vector DBs: Pinecone, Weaviate, ChromaDB

EXPERIENCE:
AI/ML Intern | Tech Startup | Jun 2024 - Nov 2024
- Built RAG pipeline reducing hallucination by 40%
- Fine-tuned LLaMA-2 for domain-specific Q&A tasks
- Implemented FastAPI microservices for ML model serving
- Developed data preprocessing pipelines using pandas

PROJECTS:
1. AI Chatbot with RAG - Built a production-ready chatbot using LangChain,
   ChromaDB, and GPT-4. Served 500+ users with 95% satisfaction.

2. Resume Screening Tool - ML-based ATS system using NLP and sentence
   transformers to match resumes with job descriptions.

3. Image Classification API - FastAPI-based REST API serving a fine-tuned
   ResNet50 model with 98% accuracy on custom dataset.

EDUCATION:
B.Tech Computer Science | Top University | 2020-2024 | CGPA: 8.5/10

CERTIFICATIONS:
- AWS Certified Machine Learning Specialty
- DeepLearning.AI TensorFlow Developer
- Google Professional ML Engineer
"""

    async def optimize_resume(self, job_id: str) -> Optional[str]:
        """
        Generate an optimized resume PDF for a specific job.
        Returns path to the generated PDF.
        """
        async with get_db_session() as session:
            repo = JobRepository(session)
            activity_repo = AgentActivityRepository(session)

            job = await repo.get_by_id(job_id)
            if not job:
                logger.error(f"Job not found: {job_id}")
                return None

            start_time = datetime.utcnow()

            try:
                master_resume = self._load_master_resume()

                # LLM optimization
                prompt = RESUME_PROMPT_TEMPLATE.format(
                    job_title=job.title,
                    company=job.company,
                    job_description=truncate_text(job.description or "", 2500),
                    master_resume=truncate_text(master_resume, 2000),
                )

                optimized_data = await self.llm.complete_json(
                    prompt=prompt,
                    system_prompt=RESUME_SYSTEM_PROMPT,
                )

                # Generate PDF
                safe_company = sanitize_filename(job.company)
                safe_title = sanitize_filename(job.title)
                filename = f"resume_{safe_company}_{safe_title}_{datetime.now().strftime('%Y%m%d')}.pdf"
                output_path = self.output_dir / filename

                await self._generate_pdf(optimized_data, output_path)

                # Update job record
                await repo.update_status(
                    job_id,
                    job.status,
                    resume_path=str(output_path),
                )

                duration_ms = int((datetime.utcnow() - start_time).total_seconds() * 1000)

                await activity_repo.create({
                    "agent_name": "ResumeAgent",
                    "activity_type": "resume_optimization",
                    "description": f"Resume optimized for: {job.title} @ {job.company}",
                    "metadata": {
                        "job_id": job_id,
                        "output_path": str(output_path),
                        "ats_keywords": optimized_data.get("ats_keywords", []),
                    },
                    "status": "success",
                    "duration_ms": duration_ms,
                })

                logger.info(f"Resume generated: {filename}")
                return str(output_path)

            except Exception as e:
                logger.error(f"Resume optimization failed for {job_id}: {e}")
                await activity_repo.create({
                    "agent_name": "ResumeAgent",
                    "activity_type": "error",
                    "description": f"Resume optimization failed: {str(e)}",
                    "metadata": {"job_id": job_id},
                    "status": "error",
                    "error": str(e),
                })
                return None

    async def _generate_pdf(self, resume_data: Dict[str, Any], output_path: Path) -> None:
        """Generate a professional PDF from resume data."""
        try:
            from reportlab.lib.pagesizes import A4
            from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
            from reportlab.lib.units import inch, cm
            from reportlab.lib import colors
            from reportlab.platypus import (
                SimpleDocTemplate, Paragraph, Spacer, HRFlowable,
                Table, TableStyle
            )

            doc = SimpleDocTemplate(
                str(output_path),
                pagesize=A4,
                rightMargin=0.75 * inch,
                leftMargin=0.75 * inch,
                topMargin=0.75 * inch,
                bottomMargin=0.75 * inch,
            )

            styles = getSampleStyleSheet()
            story = []

            # Custom styles
            header_style = ParagraphStyle(
                "Header",
                parent=styles["Normal"],
                fontSize=22,
                fontName="Helvetica-Bold",
                spaceAfter=4,
                textColor=colors.HexColor("#1a1a2e"),
            )
            contact_style = ParagraphStyle(
                "Contact",
                parent=styles["Normal"],
                fontSize=9,
                textColor=colors.HexColor("#555555"),
                spaceAfter=2,
            )
            section_style = ParagraphStyle(
                "Section",
                parent=styles["Normal"],
                fontSize=12,
                fontName="Helvetica-Bold",
                textColor=colors.HexColor("#0066cc"),
                spaceBefore=12,
                spaceAfter=4,
            )
            body_style = ParagraphStyle(
                "Body",
                parent=styles["Normal"],
                fontSize=10,
                spaceAfter=3,
                leading=14,
            )
            bullet_style = ParagraphStyle(
                "Bullet",
                parent=styles["Normal"],
                fontSize=9,
                leftIndent=15,
                spaceAfter=2,
                leading=13,
            )

            # Name
            name = resume_data.get("name", settings.candidate_name)
            story.append(Paragraph(name, header_style))

            # Contact info
            contact = resume_data.get("contact", {})
            contact_line = " | ".join(filter(None, [
                contact.get("email", settings.candidate_email),
                contact.get("phone", settings.candidate_phone),
                contact.get("location", settings.candidate_location),
                contact.get("linkedin", ""),
                contact.get("github", ""),
            ]))
            story.append(Paragraph(contact_line, contact_style))
            story.append(HRFlowable(width="100%", thickness=2, color=colors.HexColor("#0066cc")))

            # Summary
            if resume_data.get("summary"):
                story.append(Paragraph("PROFESSIONAL SUMMARY", section_style))
                story.append(Paragraph(resume_data["summary"], body_style))

            # Skills
            if resume_data.get("skills"):
                story.append(Paragraph("TECHNICAL SKILLS", section_style))
                skills = resume_data["skills"]
                primary = ", ".join(skills.get("primary", []))
                secondary = ", ".join(skills.get("secondary", []))
                if primary:
                    story.append(Paragraph(f"<b>Core:</b> {primary}", body_style))
                if secondary:
                    story.append(Paragraph(f"<b>Additional:</b> {secondary}", body_style))

            # Experience
            if resume_data.get("experience"):
                story.append(Paragraph("EXPERIENCE", section_style))
                for exp in resume_data["experience"]:
                    story.append(Paragraph(
                        f"<b>{exp.get('title', '')} — {exp.get('company', '')}</b> | {exp.get('duration', '')}",
                        body_style
                    ))
                    for highlight in exp.get("highlights", []):
                        story.append(Paragraph(f"• {highlight}", bullet_style))

            # Projects
            if resume_data.get("projects"):
                story.append(Paragraph("PROJECTS", section_style))
                for proj in resume_data["projects"]:
                    tech = ", ".join(proj.get("tech", []))
                    story.append(Paragraph(
                        f"<b>{proj.get('name', '')}</b> | {tech}",
                        body_style
                    ))
                    story.append(Paragraph(proj.get("description", ""), bullet_style))

            # Education
            if resume_data.get("education"):
                story.append(Paragraph("EDUCATION", section_style))
                for edu in resume_data["education"]:
                    line = f"<b>{edu.get('degree', '')}</b> | {edu.get('institution', '')} | {edu.get('year', '')}"
                    if edu.get("gpa"):
                        line += f" | GPA: {edu['gpa']}"
                    story.append(Paragraph(line, body_style))

            # Certifications
            if resume_data.get("certifications"):
                story.append(Paragraph("CERTIFICATIONS", section_style))
                for cert in resume_data["certifications"]:
                    story.append(Paragraph(f"• {cert}", bullet_style))

            doc.build(story)
            logger.info(f"PDF generated: {output_path}")

        except ImportError:
            logger.warning("reportlab not available, saving as text file")
            text_path = output_path.with_suffix(".txt")
            with open(text_path, "w") as f:
                import json
                f.write(json.dumps(resume_data, indent=2))
        except Exception as e:
            logger.error(f"PDF generation error: {e}")
            raise