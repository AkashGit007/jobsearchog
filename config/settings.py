"""
Application settings loaded from environment variables / .env file.
"""

from pydantic_settings import BaseSettings, SettingsConfigDict
from typing import List


class Settings(BaseSettings):
    app_env: str = "development"

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # ── LinkedIn ──────────────────────────────────────────────────────────────
    linkedin_email: str = ""
    linkedin_password: str = ""

    # ── Gmail SMTP ────────────────────────────────────────────────────────────
    gmail_address: str = ""
    gmail_app_password: str = ""

    # ── LLM ──────────────────────────────────────────────────────────────────
    openai_api_key: str = ""
    anthropic_api_key: str = ""
    llm_provider: str = "openai"          # "openai" | "anthropic"
    llm_model: str = "gpt-4o-mini"

    openai_api_key: str = ""
    anthropic_api_key: str = ""

    candidate_location: str = "India"
    candidate_name: str = ""
    candidate_phone: str = ""
    candidate_email: str = ""
    candidate_resume_path: str = ""

    # ── Application Logic ─────────────────────────────────────────────────────
    match_score_threshold: float = 70.0
    max_retry_attempts: int = 3
    search_interval_minutes: int = 5
    scheduler_start_hour: int = 8
    scheduler_end_hour: int = 13 
    prefer_easy_apply: bool = True    
    
          # 1 PM

    search_keywords: List[str] = [
        "AI", "Machine Learning", "ML Engineer", "Generative AI",
        "LLM", "NLP", "Data Scientist", "Python Developer",
        "AI Engineer", "Deep Learning", "Fresher", "Entry Level",
    ]
    preferred_location: str = "India"

    # ── Database ──────────────────────────────────────────────────────────────
    database_url: str = "sqlite+aiosqlite:///./database/jobs.db"

    # ── Paths ─────────────────────────────────────────────────────────────────
    resume_path: str = "resume/master_resume.pdf"
    reports_dir: str = "reports"
    logs_dir: str = "logs"

    # ── Security ──────────────────────────────────────────────────────────────
    secret_key: str = "change-me-in-production"

    # ── Dashboard ─────────────────────────────────────────────────────────────
    dashboard_host: str = "0.0.0.0"
    dashboard_port: int = 8000
    debug: bool = False

    openai_api_key: str = ""
    anthropic_api_key: str = ""
    llm_provider: str = "openai"
    llm_model: str = "gpt-4o-mini"


settings = Settings()