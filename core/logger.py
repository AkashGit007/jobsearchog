"""
Centralized Logging System
Uses loguru for structured, colored logging with file rotation.
"""
import os
import sys
from datetime import datetime
from pathlib import Path

from loguru import logger as _logger

from config.settings import settings


def setup_logging() -> None:
    """Configure the global logger."""
    logs_dir = Path(settings.logs_dir)
    logs_dir.mkdir(parents=True, exist_ok=True)

    # Remove default handler
    _logger.remove()

    # Console handler (colored, human-readable)
    _logger.add(
        sys.stdout,
        format=(
            "<green>{time:YYYY-MM-DD HH:mm:ss}</green> | "
            "<level>{level: <8}</level> | "
            "<cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> | "
            "<level>{message}</level>"
        ),
        level="DEBUG" if settings.app_env == "development" else "INFO",
        colorize=True,
    )

    # File handler - general log
    _logger.add(
        logs_dir / "app_{time:YYYY-MM-DD}.log",
        format="{time:YYYY-MM-DD HH:mm:ss} | {level: <8} | {name}:{function}:{line} | {message}",
        level="DEBUG",
        rotation="1 day",
        retention="30 days",
        compression="gz",
    )

    # File handler - errors only
    _logger.add(
        logs_dir / "errors_{time:YYYY-MM-DD}.log",
        format="{time:YYYY-MM-DD HH:mm:ss} | {level: <8} | {name}:{function}:{line} | {message}",
        level="ERROR",
        rotation="1 day",
        retention="60 days",
        compression="gz",
    )

    # File handler - agent actions
    _logger.add(
        logs_dir / "agents_{time:YYYY-MM-DD}.log",
        format="{time:YYYY-MM-DD HH:mm:ss} | {level: <8} | {extra[agent]:<20} | {message}",
        level="INFO",
        rotation="1 day",
        retention="30 days",
        filter=lambda record: "agent" in record["extra"],
    )


def get_logger(name: str):
    """Get a named logger instance."""
    return _logger.bind(module=name)


def get_agent_logger(agent_name: str):
    """Get a logger bound to a specific agent."""
    return _logger.bind(agent=agent_name, module=agent_name)


# Initialize on import
setup_logging()