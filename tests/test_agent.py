"""
Unit tests for LoggingAgent and ReportingAgent.
"""

import pytest
import pytest_asyncio
from datetime import datetime, date
from unittest.mock import AsyncMock, MagicMock, patch
from sqlalchemy.ext.asyncio import AsyncSession

from agents.logging_agent import LoggingAgent
from agents.reporting_agent import ReportingAgent
from database.models import ApplicationStatus, ApplicationLog


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture
def mock_db():
    """Mock AsyncSession."""
    db = AsyncMock(spec=AsyncSession)
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    db.refresh = AsyncMock()
    return db


# ── LoggingAgent Tests ────────────────────────────────────────────────────────

class TestLoggingAgent:

    @pytest.mark.asyncio
    async def test_log_applied_creates_record(self, mock_db):
        agent = LoggingAgent(mock_db)
        result = await agent.log_applied(
            job_id="job123",
            company="Acme Corp",
            job_title="AI Engineer",
            job_url="https://linkedin.com/jobs/123",
            application_method="easy_apply",
            email="hr@acme.com",
        )
        mock_db.add.assert_called_once()
        mock_db.commit.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_log_skipped(self, mock_db):
        agent = LoggingAgent(mock_db)
        await agent.log_skipped(
            job_id="job456",
            company="XYZ Tech",
            job_title="ML Engineer",
            job_url="https://linkedin.com/jobs/456",
            reason="Match score 45 below threshold 70",
        )
        added_obj = mock_db.add.call_args[0][0]
        assert added_obj.status == ApplicationStatus.SKIPPED
        assert "45" in added_obj.notes

    @pytest.mark.asyncio
    async def test_log_failed_stores_error(self, mock_db):
        agent = LoggingAgent(mock_db)
        await agent.log_failed(
            job_id="job789",
            company="Fail Inc",
            job_title="Python Dev",
            job_url="https://example.com",
            application_method="external",
            error_message="Timeout after 30s",
        )
        added_obj = mock_db.add.call_args[0][0]
        assert added_obj.status == ApplicationStatus.FAILED
        assert added_obj.error_message == "Timeout after 30s"

    @pytest.mark.asyncio
    async def test_log_duplicate(self, mock_db):
        agent = LoggingAgent(mock_db)
        await agent.log_duplicate(
            job_id="job999",
            company="Dupe Corp",
            job_title="Data Scientist",
            job_url="https://example.com/dupe",
        )
        added_obj = mock_db.add.call_args[0][0]
        assert added_obj.status == ApplicationStatus.DUPLICATE

    @pytest.mark.asyncio
    async def test_is_duplicate_returns_true_when_found(self, mock_db):
        mock_result = MagicMock()
        mock_result.scalars.return_value.first.return_value = ApplicationLog()
        mock_db.execute = AsyncMock(return_value=mock_result)

        agent = LoggingAgent(mock_db)
        assert await agent.is_duplicate("job123") is True

    @pytest.mark.asyncio
    async def test_is_duplicate_returns_false_when_not_found(self, mock_db):
        mock_result = MagicMock()
        mock_result.scalars.return_value.first.return_value = None
        mock_db.execute = AsyncMock(return_value=mock_result)

        agent = LoggingAgent(mock_db)
        assert await agent.is_duplicate("new_job_999") is False

    @pytest.mark.asyncio
    async def test_get_today_stats_structure(self, mock_db):
        logs = [
            ApplicationLog(status=ApplicationStatus.APPLIED),
            ApplicationLog(status=ApplicationStatus.APPLIED),
            ApplicationLog(status=ApplicationStatus.FAILED),
            ApplicationLog(status=ApplicationStatus.SKIPPED),
        ]
        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = logs
        mock_db.execute = AsyncMock(return_value=mock_result)

        agent = LoggingAgent(mock_db)
        stats = await agent.get_today_stats()

        assert stats["applied"] == 2
        assert stats["failed"] == 1
        assert stats["skipped"] == 1
        assert stats["total_scanned"] == 4
        assert stats["success_rate"] == 50.0


# ── ReportingAgent Tests ──────────────────────────────────────────────────────

class TestReportingAgent:

    @pytest.mark.asyncio
    async def test_generate_report_creates_csv(self, mock_db, tmp_path):
        logs = [
            ApplicationLog(
                job_id="j1",
                company="TechCo",
                job_title="AI Dev",
                job_url="https://example.com/1",
                email="hr@techco.com",
                application_method="easy_apply",
                status=ApplicationStatus.APPLIED,
                timestamp=datetime.utcnow(),
                notes="Success",
                error_message=None,
            )
        ]
        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = logs
        mock_db.execute = AsyncMock(return_value=mock_result)

        with patch("agents.reporting_agent.settings") as mock_settings:
            mock_settings.reports_dir = str(tmp_path)
            agent = ReportingAgent(mock_db)
            path = await agent.generate_daily_report(target_date=date(2024, 6, 1))

        assert path.endswith("2024-06-01.csv")
        import pandas as pd
        df = pd.read_csv(path)
        assert len(df) == 1
        assert df.iloc[0]["Company"] == "TechCo"
        assert df.iloc[0]["Applied"] == "Yes"

    @pytest.mark.asyncio
    async def test_generate_empty_report(self, mock_db, tmp_path):
        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = []
        mock_db.execute = AsyncMock(return_value=mock_result)

        with patch("agents.reporting_agent.settings") as mock_settings:
            mock_settings.reports_dir = str(tmp_path)
            agent = ReportingAgent(mock_db)
            path = await agent.generate_daily_report(target_date=date(2024, 6, 2))

        import pandas as pd
        df = pd.read_csv(path)
        assert len(df) == 0

    @pytest.mark.asyncio
    async def test_get_report_path_returns_none_if_missing(self, mock_db, tmp_path):
        with patch("agents.reporting_agent.settings") as mock_settings:
            mock_settings.reports_dir = str(tmp_path)
            agent = ReportingAgent(mock_db)
            result = await agent.get_report_path("2024-01-01")
        assert result is None