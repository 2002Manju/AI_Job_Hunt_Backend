import os
import shutil
import tempfile
from pathlib import Path

import pytest

# Configure an isolated temporary SQLite database BEFORE any application or
# database module is imported so tests never touch PostgreSQL or local .db files.
_TEST_TEMP_DIR = Path(tempfile.mkdtemp(prefix="ai_job_hunt_pytest_"))
_TEST_DB_PATH = _TEST_TEMP_DIR / "test_suite.db"

os.environ["DATABASE_URL"] = f"sqlite:///{_TEST_DB_PATH.as_posix()}"
os.environ["ENABLE_BACKGROUND_SCHEDULER"] = "false"
os.environ.setdefault("APP_ENV", "development")
os.environ.setdefault("AUTH_ALLOW_DEFAULT_USER", "true")


@pytest.fixture(scope="session", autouse=True)
def isolated_test_database():
    """Verify pytest is isolated from PostgreSQL/Supabase and clean up temp DB."""
    from app.core.config import settings
    from app.core.database import engine, init_db

    assert settings.DATABASE_URL.startswith("sqlite:///"), (
        f"Refusing to run tests against non-SQLite database: {settings.DATABASE_URL}"
    )
    assert engine.dialect.name == "sqlite"

    init_db()
    yield

    engine.dispose()
    shutil.rmtree(_TEST_TEMP_DIR, ignore_errors=True)
