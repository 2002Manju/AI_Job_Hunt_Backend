from app.agents.quality_agent import job_quality_agent
from app.models.job import Job

def test_job_quality_agent_clean_job():
    job = Job(
        id="test_1",
        source_id="jobicy",
        title="Software Engineer",
        company="Sticker Mule",
        location="Bengaluru, India",
        description="Looking for Python FastAPI React developer",
        url="https://jobicy.com/jobs/123"
    )
    result = job_quality_agent.evaluate_job_quality(job)
    assert result["risk_level"] == "LOW"
    assert result["quality_score"] == 100

def test_job_quality_agent_scam_detection():
    job = Job(
        id="test_2",
        source_id="jobicy",
        title="Copy Paste Worker",
        company="",
        location="Anywhere",
        description="Wire transfer payment daily deposit required",
        url="invalid_link"
    )
    result = job_quality_agent.evaluate_job_quality(job)
    assert result["risk_level"] in ["MEDIUM", "HIGH"]
    assert len(result["risk_flags"]) > 0
