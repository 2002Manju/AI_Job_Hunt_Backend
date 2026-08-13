import pytest
from app.core.database import SessionLocal, init_db
from app.models.user import User
from app.models.job import Job
from app.models.agent_run import AgentRun
import uuid

def test_database_init_and_tables():
    init_db()
    db = SessionLocal()
    try:
        # Create a test user
        test_email = f"test_{uuid.uuid4().hex[:8]}@example.com"
        user = User(email=test_email, name="Database Test User")
        db.add(user)
        db.commit()
        db.refresh(user)

        assert user.id is not None
        assert user.email == test_email

        # Create a test job listing
        test_hash = f"hash_{uuid.uuid4().hex}"
        job = Job(
            source_id="test_source",
            title="Backend Software Engineer",
            company="AI Innovations Inc.",
            location="Remote",
            description="Testing SQLAlchemy live database models.",
            url="https://example.com/jobs/1",
            content_hash=test_hash
        )
        db.add(job)
        db.commit()
        db.refresh(job)

        assert job.id is not None
        assert job.title == "Backend Software Engineer"

        # Create a test agent run
        agent_run = AgentRun(trigger_type="test", status="completed", jobs_found=1)
        db.add(agent_run)
        db.commit()
        db.refresh(agent_run)

        assert agent_run.id is not None
        assert agent_run.status == "completed"

        # Clean up test user & job
        db.delete(user)
        db.delete(job)
        db.delete(agent_run)
        db.commit()
    finally:
        db.close()
