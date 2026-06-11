"""
Daily Reporting Agent - Generates CSV report at 1:00 PM every day.
"""

import csv
import logging
import os
from datetime import datetime, date
from pathlib import Path
from typing import List, Optional

import pandas as pd
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from database.models import ApplicationLog, ApplicationStatus
from config.settings import settings

logger = logging.getLogger(__name__)


class ReportingAgent:
    """
    Agent that generates a daily CSV report of all job application activity.
    Runs at 1:00 PM every day and saves to reports/YYYY-MM-DD.csv
    """

    def __init__(self, db_session: AsyncSession):
        self.db = db_session
        self.reports_dir = Path(settings.reports_dir)
        self.reports_dir.mkdir(parents=True, exist_ok=True)

    async def generate_daily_report(self, target_date: Optional[date] = None) -> str:
        """
        Generate the daily CSV report for a given date (defaults to today).

        Returns:
            Path to the generated CSV file.
        """
        if target_date is None:
            target_date = datetime.utcnow().date()

        logger.info(f"Generating daily report for {target_date}...")

        # Fetch all logs for the target date
        start_dt = datetime.combine(target_date, datetime.min.time())
        end_dt = datetime.combine(target_date, datetime.max.time())

        result = await self.db.execute(
            select(ApplicationLog)
            .where(
                ApplicationLog.timestamp >= start_dt,
                ApplicationLog.timestamp <= end_dt,
            )
            .order_by(ApplicationLog.timestamp)
        )
        logs: List[ApplicationLog] = result.scalars().all()

        if not logs:
            logger.warning(f"No application logs found for {target_date}")

        # Build rows
        rows = []
        for idx, log in enumerate(logs, start=1):
            rows.append({
                "No": idx,
                "Company": log.company or "-",
                "Email Address": log.email or "-",
                "Applied": "Yes" if log.status == ApplicationStatus.APPLIED else "No",
                "Status": log.status.value.title(),
                "Error": log.error_message or "-",
                "Notes": log.notes or "-",
                "Job Link": log.job_url or "-",
                "Job Title": log.job_title or "-",
                "Method": log.application_method or "-",
                "Timestamp": log.timestamp.strftime("%Y-%m-%d %H:%M:%S"),
            })

        # Write CSV using pandas for robust formatting
        df = pd.DataFrame(rows)
        report_path = self.reports_dir / f"{target_date.strftime('%Y-%m-%d')}.csv"

        df.to_csv(report_path, index=False, encoding="utf-8-sig")

        # Also write a human-readable summary
        summary = self._build_summary(rows, target_date)
        summary_path = self.reports_dir / f"{target_date.strftime('%Y-%m-%d')}_summary.txt"
        summary_path.write_text(summary, encoding="utf-8")

        logger.info(
            f"Daily report saved: {report_path} | "
            f"Total: {len(rows)} | "
            f"Applied: {sum(1 for r in rows if r['Applied'] == 'Yes')} | "
            f"Failed: {sum(1 for r in rows if r['Status'] == 'Failed')}"
        )

        return str(report_path)

    def _build_summary(self, rows: list, target_date: date) -> str:
        """Build a text summary of the day's activity."""
        total = len(rows)
        applied = sum(1 for r in rows if r["Applied"] == "Yes")
        failed = sum(1 for r in rows if r["Status"] == "Failed")
        skipped = sum(1 for r in rows if r["Status"] == "Skipped")
        duplicate = sum(1 for r in rows if r["Status"] == "Duplicate")
        emails_sent = sum(1 for r in rows if r["Method"] == "email" and r["Applied"] == "Yes")
        success_rate = round(applied / max(total, 1) * 100, 1)

        lines = [
            "=" * 60,
            f"AI Job Application Agent — Daily Report",
            f"Date: {target_date.strftime('%B %d, %Y')}",
            "=" * 60,
            f"",
            f"  Total Jobs Scanned  : {total}",
            f"  Applications Sent   : {applied}",
            f"  Emails Sent         : {emails_sent}",
            f"  Skipped (Low Score) : {skipped}",
            f"  Failed              : {failed}",
            f"  Duplicate (Skipped) : {duplicate}",
            f"  Success Rate        : {success_rate}%",
            f"",
            "=" * 60,
            f"Top Companies Applied:",
        ]

        companies = [r["Company"] for r in rows if r["Applied"] == "Yes"]
        for company in sorted(set(companies)):
            lines.append(f"  • {company}")

        lines += [
            "",
            "=" * 60,
            f"Generated at: {datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')} UTC",
        ]

        return "\n".join(lines)

    async def get_all_report_dates(self) -> List[str]:
        """Return list of all available report dates."""
        if not self.reports_dir.exists():
            return []
        return sorted(
            [
                f.stem
                for f in self.reports_dir.glob("*.csv")
                if not f.stem.endswith("_summary")
            ],
            reverse=True,
        )

    async def get_report_path(self, date_str: str) -> Optional[str]:
        """Get path to a specific report by date string YYYY-MM-DD."""
        path = self.reports_dir / f"{date_str}.csv"
        return str(path) if path.exists() else None