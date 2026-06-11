"""
Main entrypoint — starts the FastAPI server with the scheduler embedded.
"""

import logging
import logging.config
import sys
import uvicorn
from pathlib import Path

from config.settings import settings


def setup_logging():
    Path(settings.logs_dir).mkdir(parents=True, exist_ok=True)
    logging.config.dictConfig({
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "detailed": {
                "format": "%(asctime)s [%(levelname)-8s] %(name)s: %(message)s",
                "datefmt": "%Y-%m-%d %H:%M:%S",
            }
        },
        "handlers": {
            "console": {
                "class": "logging.StreamHandler",
                "stream": "ext://sys.stdout",
                "formatter": "detailed",
            },
            "file": {
                "class": "logging.handlers.RotatingFileHandler",
                "filename": f"{settings.logs_dir}/agent.log",
                "maxBytes": 10_485_760,  # 10 MB
                "backupCount": 5,
                "formatter": "detailed",
            },
        },
        "root": {"level": "INFO", "handlers": ["console", "file"]},
        "loggers": {
            "sqlalchemy.engine": {"level": "WARNING"},
            "apscheduler": {"level": "INFO"},
        },
    })


if __name__ == "__main__":
    setup_logging()
    logger = logging.getLogger(__name__)
    logger.info("Starting AI Job Application Agent...")

    uvicorn.run(
        "dashboard.main:app",
        host=settings.dashboard_host,
        port=settings.dashboard_port,
        reload=settings.debug,
        log_config=None,  # use our own logging config
    )