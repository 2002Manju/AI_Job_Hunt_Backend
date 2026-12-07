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
from app.models.agent_run import AgentRun
from app.api.dashboard import get_dashboard_stats

def run_benchmark():
    engine = create_engine("sqlite:///:memory:", echo=False)
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    db = Session()

    queries = []
    def count_query(conn, cursor, statement, parameters, context, executemany):
        queries.append(statement)

    event.listen(engine, "before_cursor_execute", count_query)

    # 1. Seed user, resumes, profile, preference
    user = User(
        id="user_dash_1",
        email="dash@example.com",
        name="Dashboard User",
        is_admin=False,
        portal_usage={"jsearch": 15, "naukri": 8, "linkedin": 5}
    )
    db.add(user)

    resume1 = Resume(
        id="resume_dash_1",
        user_id=user.id,
        filename="Resume_1.pdf",
        file_type="pdf",
        raw_text="Python Backend Engineer"
    )
    resume2 = Resume(
        id="resume_dash_2",
        user_id=user.id,
        filename="Resume_2.pdf",
        file_type="pdf",
        raw_text="Full Stack Engineer"
    )
    db.add_all([resume1, resume2])

    pref = JobPreference(
        id="pref_dash_1",
        user_id=user.id,
        resume_id=resume1.id,
        target_roles=["Backend Engineer"],
        min_match_score=50
    )
    db.add(pref)

    # 2. Seed Jobs across portals
    portals = [
        ("naukri", 10),
        ("linkedin", 10),
        ("indeed", 8),
        ("jsearch", 2),
        ("greenhouse", 5),
        ("lever", 5),
        ("wellfound", 4),
        ("foundit", 3),
        ("bengaluru_india", 3),
    ]
    job_idx = 0
    all_seeded_jobs = []
    for portal, count in portals:
        for _ in range(count):
            job = Job(
                id=f"job_{job_idx}",
                source_id=portal,
                title=f"Engineer {job_idx}",
                company=f"Company {job_idx}",
                location="Bengaluru, India",
                description=f"Job description for {job_idx}",
                requirements=["Python"],
                posted_at=datetime.now(timezone.utc),
                url=f"https://example.com/jobs/{job_idx}",
                content_hash=f"hash_{job_idx}"
            )
            db.add(job)
            all_seeded_jobs.append(job)
            job_idx += 1

    # 3. Seed Saved Jobs & Matches
    for i in range(3):
        db.add(SavedJob(
            id=f"saved_{i}",
            user_id=user.id,
            job_id=all_seeded_jobs[i].id,
            status="saved"
        ))

    for i in range(8):
        db.add(JobMatch(
            id=f"match_{i}",
            candidate_profile_id="dummy_profile",
            resume_id=resume1.id if i % 2 == 0 else resume2.id,
            job_id=all_seeded_jobs[i].id,
            overall_score=70.0 + (i * 3.0),
            match_grade="STRONG",
            recommendation="APPLY"
        ))

    # 4. Seed Agent Runs
    for i in range(3):
        db.add(AgentRun(
            id=f"run_{i}",
            trigger_type="manual",
            status="completed",
            jobs_found=50,
            jobs_matched=8,
            notifications_sent=2,
            started_at=datetime.now(timezone.utc),
            completed_at=datetime.now(timezone.utc)
        ))

    db.commit()

    # Clear query log before executing dashboard endpoint
    queries.clear()
    tracemalloc.start()
    start_time = time.perf_counter()

    # Call endpoint directly
    response = get_dashboard_stats(
        user_id=None,
        db=db,
        current_user=user
    )

    elapsed_time = time.perf_counter() - start_time
    current_mem, peak_mem = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    total_queries = len(queries)
    select_queries = [q for q in queries if q.strip().upper().startswith("SELECT")]

    # Categorize queries
    source_queries = [q for q in queries if "source_id" in q.lower() and ("count" in q.lower() or "sum" in q.lower())]
    top_matches_joined = [q for q in queries if "job_matches" in q.lower() and "join" in q.lower() and "limit" in q.lower()]
    top_matches_loop_lookups = [q for q in queries if ("jobs.id = " in q.lower() or "resumes.id = " in q.lower()) and "join" not in q.lower()]

    print("=== DASHBOARD BENCHMARK RESULTS ===")
    print(f"Total SQL Statements: {total_queries}")
    print(f"SELECT Queries: {len(select_queries)}")
    print(f"Source Aggregation Queries: {len(source_queries)}")
    print(f"Top Matches Eager/Joined Query: {len(top_matches_joined)}")
    print(f"Top Matches Loop Lookups (N+1): {len(top_matches_loop_lookups)}")
    print(f"Latency: {elapsed_time * 1000:.2f} ms")
    print(f"Peak Memory: {peak_mem / 1024:.2f} KB")
    print(f"KPI stats: {response['kpi']}")
    print(f"Portal counts: {response['portal_counts']}")
    print(f"Top matches returned: {len(response['top_matches'])}")

    print("\n--- Intercepted Queries ---")
    for i, q in enumerate(queries, 1):
        single_line = " ".join(q.split())
        print(f"[{i}] {single_line[:120]}...")

    db.close()
    return {
        "total_queries": total_queries,
        "select_queries": len(select_queries),
        "source_queries": len(source_queries),
        "top_matches_lookups": len(top_matches_loop_lookups),
        "latency_ms": elapsed_time * 1000,
        "response": response
    }

if __name__ == "__main__":
    run_benchmark()
