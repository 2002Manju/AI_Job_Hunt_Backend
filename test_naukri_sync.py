import asyncio
from app.collectors.naukri_collector import naukri_job_collector

async def run_sync():
    jobs = await naukri_job_collector.search_jobs(query='Full Stack Developer', location='Bengaluru', limit=5)
    print(f'Naukri returned {len(jobs)} jobs:')
    for j in jobs:
        print(f'  - {j.title} @ {j.company} | source_id={j.source_id}')

asyncio.run(run_sync())
