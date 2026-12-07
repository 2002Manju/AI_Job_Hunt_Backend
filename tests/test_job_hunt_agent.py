from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.agents.job_hunt_agent import job_hunt_agent
from app.core.database import Base, get_db
from app.core.security import require_admin
from app.main import app
from app.models.agent_run import AgentRun
from app.models.application import Application
from app.models.candidate_profile import CandidateProfile
from app.models.job import Job
from app.models.job_match import JobMatch
from app.models.notification import Notification
from app.models.resume import Resume
from app.models.saved_job import SavedJob
from app.models.user import User


@pytest.fixture()
def admin_agent_client():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    AgentRun.__table__.create(bind=engine)
    testing_session = sessionmaker(bind=engine, autocommit=False, autoflush=False)

    def override_get_db():
        db = testing_session()
        try:
            yield db
        finally:
            db.close()

    def override_require_admin():
        return User(
            id="test-admin",
            email="admin@example.com",
            name="Test Administrator",
            is_admin=True,
        )

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[require_admin] = override_require_admin
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()
    engine.dispose()


def test_get_agent_history(admin_agent_client):
    response = admin_agent_client.get("/api/v1/agent/history")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "success"
    assert data["items"] == []


def test_trigger_agent_run_dry_run(admin_agent_client, monkeypatch):
    runner = AsyncMock(
        return_value={
            "status": "success",
            "run_id": "dry-run-id",
            "dry_run": True,
        }
    )
    monkeypatch.setattr(job_hunt_agent, "run_daily_job_hunt", runner)

    response = admin_agent_client.post("/api/v1/agent/run?dry_run=true")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "success"
    assert data["run_id"] == "dry-run-id"
    assert data["dry_run"] is True


def test_cleanup_expired_jobs_protects_saved_applications_and_notifications():
    """Verify 7-day cleanup keeps referenced jobs & history even with FK CASCADE enabled."""
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _enable_sqlite_fks(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    db = TestingSession()

    try:
        now = datetime.now(timezone.utc)
        old_ts = now - timedelta(days=10)
        fresh_ts = now - timedelta(days=2)

        user = User(id="u1", email="candidate@example.com", name="Candidate")
        resume = Resume(id="r1", user_id="u1", filename="cv.pdf", file_type="pdf", raw_text="Python")
        profile = CandidateProfile(id="p1", user_id="u1", resume_id="r1")
        db.add_all([user, resume, profile])
        db.flush()

        job_saved = Job(
            id="job_saved", source_id="greenhouse", title="Saved Role", company="CoA",
            description="Desc", url="https://example.com/1", content_hash="h_saved", ingested_at=old_ts,
        )
        job_applied = Job(
            id="job_applied", source_id="lever", title="Applied Role", company="CoB",
            description="Desc", url="https://example.com/2", content_hash="h_applied", ingested_at=old_ts,
        )
        job_notified = Job(
            id="job_notified", source_id="remotive", title="Notified Role", company="CoC",
            description="Desc", url="https://example.com/3", content_hash="h_notified", ingested_at=old_ts,
        )
        job_unreferenced = Job(
            id="job_unref", source_id="jobicy", title="Old Unsaved Role", company="CoD",
            description="Desc", url="https://example.com/4", content_hash="h_unref", ingested_at=old_ts,
        )
        job_fresh = Job(
            id="job_fresh", source_id="greenhouse", title="Fresh Role", company="CoE",
            description="Desc", url="https://example.com/5", content_hash="h_fresh", ingested_at=fresh_ts,
        )
        db.add_all([job_saved, job_applied, job_notified, job_unreferenced, job_fresh])
        db.flush()

        saved_row = SavedJob(id="sv1", user_id="u1", job_id="job_saved", status="saved")
        app_row = Application(id="app1", user_id="u1", job_id="job_applied", status="applied")
        notif_row = Notification(id="n1", user_id="u1", job_id="job_notified", channel="telegram", status="sent")
        unref_match = JobMatch(
            id="m_unref", candidate_profile_id="p1", resume_id="r1", job_id="job_unref", overall_score=55.0
        )
        db.add_all([saved_row, app_row, notif_row, unref_match])
        db.commit()

        deleted_count = job_hunt_agent._cleanup_expired_jobs(db=db, retention_days=7)

        assert deleted_count == 1
        assert db.query(Job).filter(Job.id == "job_saved").first() is not None
        assert db.query(Job).filter(Job.id == "job_applied").first() is not None
        assert db.query(Job).filter(Job.id == "job_notified").first() is not None
        assert db.query(Job).filter(Job.id == "job_fresh").first() is not None
        assert db.query(Job).filter(Job.id == "job_unref").first() is None

        assert db.query(SavedJob).filter(SavedJob.id == "sv1").first() is not None
        assert db.query(Application).filter(Application.id == "app1").first() is not None
        assert db.query(Notification).filter(Notification.id == "n1").first() is not None
        assert db.query(JobMatch).filter(JobMatch.id == "m_unref").first() is None
    finally:
        db.close()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()
