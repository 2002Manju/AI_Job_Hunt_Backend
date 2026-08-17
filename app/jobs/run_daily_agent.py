import asyncio
import logging
import sys
from datetime import datetime, timezone

from app.core.database import SessionLocal
from app.agents.job_hunt_agent import job_hunt_agent

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger("ai_job_hunt_backend.scheduler.entrypoint")

async def main():
    logger.info(f"=== Starting Scheduled Autonomous Job Hunt Run at {datetime.now(timezone.utc).isoformat()} ===")
    db = SessionLocal()
    try:
        res = await job_hunt_agent.run_daily_job_hunt(db=db, trigger_type="scheduler", dry_run=False)
        logger.info(f"=== Scheduled Run Result: {res} ===")
    except Exception as e:
        logger.error(f"Scheduled Autonomous Job Hunt Run failed: {e}")
        sys.exit(1)
    finally:
        db.close()

if __name__ == "__main__":
    asyncio.run(main())
