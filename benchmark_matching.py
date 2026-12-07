import asyncio
import time
import tracemalloc
from datetime import datetime, timezone
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.core.database import Base
from app.models.user import User
from app.models.resume import Resume
from app.models.candidate_profile import CandidateProfile
from app.models.job_preference import JobPreference
from app.models.job import Job
from app.models.job_match import JobMatch
from app.models.saved_job import SavedJob
from app.services.matching.engine import matching_engine

def run_benchmark(num_jobs: int = 200):
    engine = create_engine("sqlite:///:memory:", echo=False)
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    db = Session()

    # Track SQL queries
    query_count = 0
    def count_query(conn, cursor, statement, parameters, context, executemany):
        nonlocal query_count
        query_count += 1

    event.listen(engine, "before_cursor_execute", count_query)

    # 1. Seed user, resume, profile, preference
    user = User(
        id="user_bench_1",
        email="bench@example.com",
        name="Benchmark User",
        is_admin=False
    )
    db.add(user)

    resume = Resume(
        id="resume_bench_1",
        user_id=user.id,
        filename="Benchmark_Resume.pdf",
        file_type="pdf",
        raw_text="Experienced Python Backend Developer with FastAPI, PostgreSQL, Docker, AWS."
    )
    db.add(resume)

    profile = CandidateProfile(
        id="profile_bench_1",
        user_id=user.id,
        resume_id=resume.id,
        full_name="Benchmark User",
        skills=["Python", "FastAPI", "PostgreSQL", "Docker", "AWS", "Redis"],
        target_roles=["Backend Engineer", "Python Developer"],
        experience=[{"title": "Backend Engineer", "company": "Tech Corp"}],
        total_experience_years=4.0,
        education=["B.Tech in Computer Science"],
        location="Bengaluru, India"
    )
    db.add(profile)

    preference = JobPreference(
        id="pref_bench_1",
        user_id=user.id,
        resume_id=resume.id,
        target_roles=["Backend Engineer", "Python Developer"],
        preferred_locations=["Bengaluru", "Remote"],
        remote_type="ANY",
        experience_level="MID",
        min_match_score=50,
        excluded_companies=["Excluded Corp"],
        excluded_locations=["Excluded City"]
    )
    db.add(preference)

    # 2. Seed jobs
    for i in range(num_jobs):
        is_high_fit = (i % 2 == 0)
        job = Job(
            id=f"job_{i}",
            source_id="bengaluru_india" if i % 3 == 0 else "naukri",
            title="Senior Python Backend Engineer" if is_high_fit else "Frontend React Developer",
            company=f"Company {i}",
            location="Bengaluru, India" if i % 2 == 0 else "Remote",
            is_remote=(i % 2 == 1),
            job_type="FULL_TIME",
            description="Python FastAPI PostgreSQL AWS cloud engineering backend role." if is_high_fit else "React CSS frontend.",
            requirements=["Python", "FastAPI", "PostgreSQL", "AWS"] if is_high_fit else ["React", "CSS", "HTML"],
            posted_at=datetime.now(timezone.utc),
            url=f"https://example.com/jobs/{i}",
            content_hash=f"hash_{i}"
        )
        db.add(job)

    db.commit()

    # Reset query counter before running matching
    query_count = 0
    tracemalloc.start()
    start_time = time.perf_counter()

    # Run matching
    result = asyncio.run(matching_engine.match_resume(resume.id, db))

    elapsed_time = time.perf_counter() - start_time
    current_mem, peak_mem = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    total_matches = db.query(JobMatch).filter(JobMatch.candidate_profile_id == profile.id).count()
    total_saved = db.query(SavedJob).filter(SavedJob.user_id == user.id).count()

    print(f"--- BENCHMARK RESULTS ({num_jobs} JOBS) ---")
    print(f"SQL Queries Executed: {query_count}")
    print(f"Execution Time: {elapsed_time:.4f} seconds ({elapsed_time*1000:.2f} ms)")
    print(f"Total Jobs Evaluated: {result['total_jobs_evaluated']}")
    print(f"Matches Persisted: {total_matches}")
    print(f"Saved Jobs Persisted: {total_saved}")
    print(f"Peak Memory: {peak_mem / 1024:.2f} KB")

    db.close()
    return {
        "num_jobs": num_jobs,
        "query_count": query_count,
        "elapsed_time_s": elapsed_time,
        "matches": total_matches,
        "saved": total_saved,
        "peak_mem_kb": peak_mem / 1024
    }

if __name__ == "__main__":
    run_benchmark(200)
