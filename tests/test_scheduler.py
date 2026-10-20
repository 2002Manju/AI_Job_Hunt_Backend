from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.agents.job_hunt_agent import AutonomousJobDiscoveryAgent, job_hunt_agent
from app.core.config import settings
from app.core.database import get_db
from app.main import app
from app.models.agent_run import AgentRun

VALID_SECRET = "scheduler-secret-with-at-least-32-characters"


@pytest.fixture()
def scheduler_client():
    fake_db = object()

    def override_get_db():
        yield fake_db

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as client:
        yield client, fake_db
    app.dependency_overrides.clear()


def test_scheduled_run_fails_closed_when_not_configured(
    scheduler_client,
    monkeypatch,
):
    client, _ = scheduler_client
    monkeypatch.setattr(settings, "CRON_SECRET", None)

    response = client.post("/api/v1/agent/scheduled-run")

    assert response.status_code == 503
    assert response.json()["detail"] == "External scheduler is not configured."


@pytest.mark.parametrize("headers", [{}, {"X-Cron-Secret": "wrong-secret"}])
def test_scheduled_run_rejects_invalid_credentials(
    scheduler_client,
    monkeypatch,
    headers,
):
    client, _ = scheduler_client
    monkeypatch.setattr(settings, "CRON_SECRET", VALID_SECRET)

    response = client.post("/api/v1/agent/scheduled-run", headers=headers)

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid scheduler credential."


def test_scheduled_run_uses_scheduler_trigger(
    scheduler_client,
    monkeypatch,
):
    client, fake_db = scheduler_client
    monkeypatch.setattr(settings, "CRON_SECRET", VALID_SECRET)
    runner = AsyncMock(
        return_value={
            "status": "success",
            "trigger_type": "scheduler",
            "dry_run": False,
        }
    )
    monkeypatch.setattr(job_hunt_agent, "run_daily_job_hunt", runner)

    response = client.post(
        "/api/v1/agent/scheduled-run",
        headers={"X-Cron-Secret": VALID_SECRET},
        json={},
    )

    assert response.status_code == 200
    assert response.json()["trigger_type"] == "scheduler"
    runner.assert_awaited_once_with(
        db=fake_db,
        trigger_type="scheduler",
        dry_run=False,
    )


@pytest.mark.asyncio
async def test_agent_skips_recent_running_execution():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    AgentRun.__table__.create(bind=engine)
    testing_session = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    db = testing_session()
    db.add(
        AgentRun(
            id="active-run",
            trigger_type="scheduler",
            status="running",
            started_at=datetime.now(timezone.utc),
        )
    )
    db.commit()

    agent = AutonomousJobDiscoveryAgent()
    result = await agent.run_daily_job_hunt(db=db, trigger_type="scheduler")

    assert result == {
        "status": "skipped",
        "reason": "agent_run_already_in_progress",
        "run_id": "active-run",
    }
    assert db.query(AgentRun).count() == 1

    db.close()
    engine.dispose()
