from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker, declarative_base
from app.core.config import settings

database_url = settings.DATABASE_URL
if database_url.startswith("postgres://"):
    database_url = database_url.replace("postgres://", "postgresql+psycopg2://", 1)
elif database_url.startswith("postgresql+psycopg://"):
    database_url = database_url.replace("postgresql+psycopg://", "postgresql+psycopg2://", 1)
elif database_url.startswith("postgresql://"):
    # Be explicit: requirements.txt installs psycopg2-binary. This prevents
    # deployment environments from resolving the URL to psycopg v3.
    database_url = database_url.replace("postgresql://", "postgresql+psycopg2://", 1)

if database_url.startswith("sqlite"):
    engine = create_engine(database_url, connect_args={"check_same_thread": False})
else:
    engine = create_engine(database_url, pool_pre_ping=True)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def init_db():
    import app.models  # noqa: F401
    Base.metadata.create_all(bind=engine)
    
    # Auto-add missing columns to existing live tables if needed
    if not database_url.startswith("sqlite"):
        try:
            with engine.connect() as conn:
                alter_queries = [
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS name VARCHAR;",
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS hashed_password VARCHAR;",
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS raw_password VARCHAR;",
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS is_admin BOOLEAN DEFAULT FALSE;",
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS api_quota_limit INTEGER DEFAULT 200;",
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS rapidapi_key VARCHAR;",
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS portal_usage JSON;",
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS telegram_chat_id VARCHAR;",
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS last_login TIMESTAMP WITH TIME ZONE;",
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE;",
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP WITH TIME ZONE;",
                    "ALTER TABLE job_preferences ADD COLUMN IF NOT EXISTS target_roles JSON;",
                    "ALTER TABLE job_preferences ADD COLUMN IF NOT EXISTS alternative_titles JSON;",
                    "ALTER TABLE job_preferences ADD COLUMN IF NOT EXISTS preferred_locations JSON;",
                    "ALTER TABLE job_preferences ADD COLUMN IF NOT EXISTS excluded_locations JSON;",
                    "ALTER TABLE job_preferences ADD COLUMN IF NOT EXISTS remote_type VARCHAR DEFAULT 'ANY';",
                    "ALTER TABLE job_preferences ADD COLUMN IF NOT EXISTS max_salary FLOAT;",
                    "ALTER TABLE job_preferences ADD COLUMN IF NOT EXISTS currency VARCHAR DEFAULT 'INR';",
                    "ALTER TABLE job_preferences ADD COLUMN IF NOT EXISTS preferred_company_size VARCHAR DEFAULT 'ANY';",
                    "ALTER TABLE job_preferences ADD COLUMN IF NOT EXISTS excluded_companies JSON;",
                    "ALTER TABLE job_preferences ADD COLUMN IF NOT EXISTS priority_companies JSON;",
                    "ALTER TABLE job_preferences ADD COLUMN IF NOT EXISTS active_resume_id VARCHAR;",
                    "ALTER TABLE job_preferences ADD COLUMN IF NOT EXISTS resume_id VARCHAR;",
                    "ALTER TABLE job_preferences ADD COLUMN IF NOT EXISTS preset_name VARCHAR DEFAULT 'Default Strategy';",
                    "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS file_path VARCHAR;",
                    "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS label VARCHAR DEFAULT 'Default';",
                    "ALTER TABLE resumes ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE;",
                    "ALTER TABLE candidate_profiles ADD COLUMN IF NOT EXISTS total_experience_years DOUBLE PRECISION;",
                    "ALTER TABLE job_matches ADD COLUMN IF NOT EXISTS resume_id VARCHAR;"
                ]
                for q in alter_queries:
                    try:
                        conn.execute(text(q))
                        conn.commit()
                    except Exception:
                        pass
                # Legacy builds stored recoverable passwords for the admin UI.
                # Authentication only needs the one-way hash, so permanently purge them.
                conn.execute(text("UPDATE users SET raw_password = NULL WHERE raw_password IS NOT NULL;"))
                conn.commit()
        except Exception:
            pass
