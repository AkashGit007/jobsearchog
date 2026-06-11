# 🤖 AI Job Application Agent

An autonomous, production-grade Python system that searches LinkedIn for AI/ML jobs, evaluates them using LLMs, and automatically applies — every 5 minutes from 8 AM to 1 PM.

---

## Architecture Overview

```
┌─────────────────────────────────────────────────────────┐
│                    APScheduler (IST)                    │
│         Every 5 min: 08:00–13:00 | Report @ 13:00      │
└──────────────────────────┬──────────────────────────────┘
                           │
          ┌────────────────▼────────────────┐
          │         Job Search Agent        │  ← LinkedIn via Playwright
          └────────────────┬────────────────┘
                           │ new jobs
          ┌────────────────▼────────────────┐
          │         JD Analysis Agent       │  ← LLM scores 0-100
          └────────────────┬────────────────┘
                           │ score ≥ threshold
          ┌────────────────▼────────────────┐
          │    Resume Optimization Agent    │  ← Tailored PDF per JD
          └────────────────┬────────────────┘
                           │
          ┌────────────────▼────────────────┐
          │       Application Agent         │
          │  Easy Apply / External / Email  │
          └────────────────┬────────────────┘
                           │
          ┌────────────────▼────────────────┐
          │         Logging Agent           │  ← SQLite audit trail
          └─────────────────────────────────┘
                           │
          ┌────────────────▼────────────────┐
          │       Reporting Agent (1PM)     │  ← CSV + summary TXT
          └─────────────────────────────────┘
```

---

## Quick Start

### 1. Clone and configure

```bash
git clone <repo>
cd ai_job_agent
cp .env.example .env
# Edit .env with your credentials
```

### 2. Add your resume

Place your resume PDF at:
```
resume/master_resume.pdf
```

### 3. Run with Docker (recommended)

```bash
docker-compose up --build
```

Dashboard: http://localhost:8000

### 4. Run locally

```bash
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium
python main.py
```

---

## Project Structure

```
ai_job_agent/
├── agents/
│   ├── job_search_agent.py      # LinkedIn search via Playwright
│   ├── jd_analysis_agent.py     # LLM-based JD scoring
│   ├── resume_agent.py          # Resume optimization + PDF export
│   ├── email_agent.py           # Email generation (SMTP)
│   ├── application_agent.py     # Apply: Easy/External/Email
│   ├── logging_agent.py         # ✅ Audit trail to SQLite
│   └── reporting_agent.py       # ✅ Daily CSV at 1 PM
├── config/
│   └── settings.py              # Pydantic settings from .env
├── dashboard/
│   ├── main.py                  # ✅ FastAPI API + routes
│   ├── schemas.py               # Pydantic response models
│   └── index.html               # ✅ Built-in dark UI dashboard
├── db/
│   ├── models.py                # SQLAlchemy ORM models
│   └── session.py               # Async engine + session
├── tests/
│   └── test_agents.py           # ✅ Unit tests (pytest-asyncio)
├── reports/                     # Auto-generated daily CSVs
├── logs/                        # Rotating log files
├── resume/                      # Place master_resume.pdf here
├── scheduler.py                 # ✅ APScheduler orchestrator
├── main.py                      # Entrypoint + logging setup
├── requirements.txt
├── Dockerfile
├── docker-compose.yml
└── .env.example
```

---

## Configuration (.env)

| Variable | Description | Default |
|---|---|---|
| `LINKEDIN_EMAIL` | LinkedIn account email | — |
| `LINKEDIN_PASSWORD` | LinkedIn password | — |
| `GMAIL_ADDRESS` | Gmail for email apply | — |
| `GMAIL_APP_PASSWORD` | Gmail 16-char app password | — |
| `LLM_PROVIDER` | `openai` or `anthropic` | `openai` |
| `LLM_MODEL` | Model name | `gpt-4o-mini` |
| `MATCH_SCORE_THRESHOLD` | Min score to apply (0-100) | `70.0` |
| `MAX_RETRY_ATTEMPTS` | Retries on failure | `3` |
| `SEARCH_INTERVAL_MINUTES` | Cycle interval | `5` |
| `SCHEDULER_START_HOUR` | Start hour IST | `8` |
| `SCHEDULER_END_HOUR` | End hour IST | `13` |

---

## Dashboard Pages

| Page | URL | Description |
|---|---|---|
| Overview | `/` | Stats + recent activity |
| Live Jobs | `/` → Live Jobs tab | Pending applications |
| Applied | `/` → Applied tab | Successfully applied |
| Failed | `/` → Failed tab | Failed applications |
| Logs | `/` → Activity tab | Full audit log |
| Reports | `/` → CSV Reports tab | Download daily CSVs |

### API Endpoints

```
GET  /api/stats                  → Today's summary stats
GET  /api/jobs                   → All jobs (filterable by status)
GET  /api/jobs/live              → Pending jobs
GET  /api/jobs/applied           → Applied jobs
GET  /api/jobs/failed            → Failed jobs
GET  /api/logs                   → Application logs (paginated)
GET  /api/reports                → List available reports
GET  /api/reports/{date}/download → Download CSV
POST /api/reports/generate       → Trigger report now
GET  /health                     → Health check
```

---

## CSV Report Format

Saved to `reports/YYYY-MM-DD.csv`:

| No | Company | Email Address | Applied | Status | Error | Notes | Job Link | Job Title | Method | Timestamp |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | Acme Corp | hr@acme.com | Yes | Applied | - | Match score: 85 | URL | AI Engineer | easy_apply | 2024-06-08 09:15 |

---

## Running Tests

```bash
pytest tests/ -v
```

---

## Gmail Setup (for email applications)

1. Enable 2FA on your Google account
2. Go to Google Account → Security → App Passwords
3. Generate a 16-character app password
4. Set `GMAIL_APP_PASSWORD` in `.env`

---

## Security Notes

- ✅ All credentials stored in `.env` — never committed
- ✅ `.env` listed in `.gitignore`
- ✅ No hardcoded secrets anywhere in source
- ✅ Passwords loaded via `pydantic-settings`

---

## Deployment (Production)

```bash
# Build and start
docker-compose up -d --build

# View logs
docker-compose logs -f job-agent

# Stop
docker-compose down
```

For cloud deployment (AWS/GCP/Azure), set all `.env` variables as container environment variables or use a secrets manager.