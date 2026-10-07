# AI Job Hunt Agent — Backend REST API Service

FastAPI-powered Clean Architecture REST API service for the autonomous **AI Job Hunt Agent** project. Handles live PostgreSQL/Supabase database persistence, document parsing (PDF & DOCX), pluggable multi-provider AI routing, candidate matching, and notification dispatch.

---

## 🏗️ Tech Stack

* **Framework:** FastAPI (Python 3.11+ / 3.14)
* **API Server:** Uvicorn (ASGI)
* **ORM & Database:** SQLAlchemy 2.0 + Supabase PostgreSQL (`pgvector`) & SQLite local fallback
* **Data Validation:** Pydantic v2 & `pydantic-settings`
* **Document Parsing:** PyMuPDF (`pymupdf`) & `python-docx`
* **AI Providers:** Pluggable connectors for OpenRouter, Groq, Google Gemini, and local Ollama
* **Testing:** `pytest` & `pytest-asyncio`

---

## 🚀 Quick Setup & Local Run

### 1. Configure Environment Variables
Copy `.env.example` to `.env`:
```powershell
copy .env.example .env
```

Ensure your `DATABASE_URL` and AI API keys (`GROQ_API_KEY`, `OPENROUTER_API_KEY`, `GEMINI_API_KEY`) are set in `.env`.

## Migrate local SQLite data to Supabase

Keep `ai_job_hunt.db` as the source backup, set `DATABASE_URL` in `.env` to the
Supabase shared-pooler PostgreSQL URI, and preview the migration:

```powershell
python scripts\migrate_sqlite_to_postgres.py
```

After checking the displayed row counts, execute the transactional migration:

```powershell
python scripts\migrate_sqlite_to_postgres.py --execute
```

The migration preserves IDs and foreign-key relationships, merges existing
users by email and jobs by content hash, and does not copy plaintext password
values. Existing password hashes are retained so migrated users can log in.

### 2. Run API Server

```powershell
.\venv\Scripts\uvicorn.exe app.main:app --reload --port 8000
```

> 🌐 **Backend URLs:**
> * Interactive API Docs (Swagger): `http://localhost:8000/docs`
> * System Health Endpoint: `http://localhost:8000/api/v1/health`

---

## 🧪 Running Tests

```powershell
.\venv\Scripts\pytest.exe
```

---

## 📁 Architecture Overview

```text
backend/
├── app/
│   ├── api/          # FastAPI REST Routers (/health, /resumes, /ai, etc.)
│   ├── core/         # Config, Database engine, and settings
│   ├── models/       # SQLAlchemy ORM Database Models (10 Entities)
│   ├── schemas/      # Pydantic Request/Response Data Schemas
│   ├── services/     # Business logic & AIService failover manager
│   ├── providers/    # Pluggable AI Provider connectors (Gemini, Groq, OpenRouter, Ollama)
│   ├── agents/       # AI Autonomous Agents (Resume, Job Matcher, Job Quality)
│   ├── collectors/   # Job board connectors
│   └── utils/        # Document parsers (pdf_parser, docx_parser)
├── tests/            # Automated Pytest unit test suite
├── .env              # Local environment configuration
└── requirements.txt  # Python package dependencies
```
