from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.agents.job_hunt_agent import job_hunt_agent
from app.core.database import get_db
from app.core.security import require_admin
from app.main import app
from app.models.agent_run import AgentRun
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
