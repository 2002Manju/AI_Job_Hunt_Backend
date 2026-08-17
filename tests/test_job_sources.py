import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.collectors.india_jobs_collector import IndiaJobsCollector
from app.collectors.registry import job_source_registry

client = TestClient(app)

@pytest.mark.asyncio
async def test_india_job_source_search():
    source = IndiaJobsCollector()
    assert source.source_id == "bengaluru_india"

    jobs = await source.search_jobs(limit=5)
    assert len(jobs) > 0
    first_job = jobs[0]

    assert first_job.title is not None
    assert first_job.company is not None
    assert first_job.location is not None
    assert first_job.content_hash is not None

def test_list_collectors_endpoint():
    response = client.get("/api/v1/collectors")
    assert response.status_code == 200
    data = response.json()
    assert "sources" in data
    assert len(data["sources"]) > 0

def test_test_collector_endpoint():
    response = client.post("/api/v1/collectors/test?source_id=bengaluru_india&limit=5")
    assert response.status_code == 200
    data = response.json()
    assert data["total"] > 0
    assert len(data["items"]) > 0
