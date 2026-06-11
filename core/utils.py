"""
Utility Functions
Common helpers: delays, hashing, email parsing, retry logic.
"""
import asyncio
import hashlib
import random
import re
import string
from datetime import datetime
from typing import Any, Callable, Optional, TypeVar
from functools import wraps

from tenacity import (
    retry,
    stop_after_attempt,
    wait_exponential,
    retry_if_exception_type,
    before_sleep_log,
)

from config.settings import settings
from core.logger import get_logger

logger = get_logger(__name__)
T = TypeVar("T")


async def human_delay(
    min_s: Optional[float] = None,
    max_s: Optional[float] = None,
) -> None:
    """Randomized delay to simulate human behavior."""
    lo = min_s if min_s is not None else settings.min_delay_seconds
    hi = max_s if max_s is not None else settings.max_delay_seconds
    delay = random.uniform(lo, hi)
    logger.debug(f"Human delay: {delay:.2f}s")
    await asyncio.sleep(delay)


def generate_job_id(linkedin_id: Optional[str] = None, url: Optional[str] = None) -> str:
    """Generate stable job ID from LinkedIn ID or URL."""
    if linkedin_id:
        return hashlib.sha256(f"linkedin:{linkedin_id}".encode()).hexdigest()[:32]
    if url:
        return hashlib.sha256(url.encode()).hexdigest()[:32]
    return hashlib.sha256(
        (datetime.utcnow().isoformat() + str(random.random())).encode()
    ).hexdigest()[:32]


def extract_emails(text: str) -> list[str]:
    """Extract all email addresses from text."""
    pattern = r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b'
    return list(set(re.findall(pattern, text)))


def clean_text(text: str) -> str:
    """Clean and normalize text content."""
    if not text:
        return ""
    # Remove excessive whitespace
    text = re.sub(r'\s+', ' ', text)
    # Remove special characters but keep basic punctuation
    text = text.strip()
    return text


def truncate_text(text: str, max_length: int = 2000) -> str:
    """Truncate text to max length."""
    if len(text) <= max_length:
        return text
    return text[:max_length] + "..."


def is_within_schedule() -> bool:
    """Check if current time is within the scheduler window."""
    now = datetime.now()
    start = now.replace(
        hour=settings.scheduler_start_hour,
        minute=settings.scheduler_start_minute,
        second=0,
        microsecond=0,
    )
    end = now.replace(
        hour=settings.scheduler_end_hour,
        minute=settings.scheduler_end_minute,
        second=0,
        microsecond=0,
    )
    return start <= now <= end


def retry_on_error(
    max_attempts: int = 3,
    wait_min: float = 2.0,
    wait_max: float = 30.0,
):
    """Decorator for async retry with exponential backoff."""
    def decorator(func: Callable):
        @retry(
            stop=stop_after_attempt(max_attempts),
            wait=wait_exponential(multiplier=1, min=wait_min, max=wait_max),
            retry=retry_if_exception_type(Exception),
        )
        @wraps(func)
        async def wrapper(*args, **kwargs):
            return await func(*args, **kwargs)
        return wrapper
    return decorator


def safe_get(d: dict, *keys: str, default: Any = None) -> Any:
    """Safely get nested dict values."""
    for key in keys:
        if not isinstance(d, dict):
            return default
        d = d.get(key, default)
    return d


def format_date(dt: Optional[datetime]) -> str:
    """Format datetime for display."""
    if not dt:
        return "N/A"
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def calculate_success_rate(applied: int, total: int) -> float:
    """Calculate success rate as percentage."""
    if total == 0:
        return 0.0
    return round((applied / total) * 100, 2)


def sanitize_filename(name: str) -> str:
    """Sanitize string for use as filename."""
    valid_chars = f"-_.() {string.ascii_letters}{string.digits}"
    return "".join(c for c in name if c in valid_chars).strip()


"""
Human-like delay utilities to avoid bot detection.
"""

import asyncio
import random
import logging

logger = logging.getLogger(__name__)


async def human_delay(min_seconds: float = 2.0, max_seconds: float = 5.0) -> None:
    """Sleep for a random duration to mimic human behaviour."""
    delay = random.uniform(min_seconds, max_seconds)
    logger.debug(f"Human delay: {delay:.2f}s")
    await asyncio.sleep(delay)


async def typing_delay(text_length: int) -> None:
    """Simulate realistic typing speed (avg ~200ms per character with variance)."""
    base_delay = text_length * random.uniform(0.05, 0.15)
    await asyncio.sleep(base_delay)


async def page_load_delay() -> None:
    """Simulate waiting for a page to load."""
    await human_delay(1.5, 4.0)


async def action_delay() -> None:
    """Short delay between UI actions."""
    await human_delay(0.5, 1.5)