from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.core.config import settings
from app.api.health import router as health_router
from app.api.resumes import router as resumes_router
from app.api.ai import router as ai_router
from app.api.profiles import router as profiles_router
from app.api.preferences import router as preferences_router
from app.api.collectors import router as collectors_router
from app.api.jobs import router as jobs_router
from app.api.matching import router as matching_router
from app.api.dashboard import router as dashboard_router
from app.api.notifications import router as notifications_router
from app.api.agent import router as agent_router
from app.api.saved_jobs import router as saved_jobs_router
from app.api.auth import router as auth_router
from app.api.admin import router as admin_router
from app.api.companies import router as companies_router
from app.api.applications import router as applications_router
from app.core.database import init_db
import logging

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger("ai_job_hunt_backend")

# Initialize DB tables on startup
try:
    init_db()
except Exception as e:
    logger.warning(f"Database initialization warning: {e}")

app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    openapi_url=f"{settings.API_V1_STR}/openapi.json"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_origin_regex=r"^https:\/\/.*\.vercel\.app$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health_router, prefix=settings.API_V1_STR)
app.include_router(resumes_router, prefix=settings.API_V1_STR)
app.include_router(ai_router, prefix=settings.API_V1_STR)
app.include_router(profiles_router, prefix=settings.API_V1_STR)
app.include_router(preferences_router, prefix=settings.API_V1_STR)
app.include_router(collectors_router, prefix=settings.API_V1_STR)
app.include_router(jobs_router, prefix=settings.API_V1_STR)
app.include_router(matching_router, prefix=settings.API_V1_STR)
app.include_router(dashboard_router, prefix=settings.API_V1_STR)
app.include_router(notifications_router, prefix=settings.API_V1_STR)
app.include_router(agent_router, prefix=settings.API_V1_STR)
app.include_router(saved_jobs_router, prefix=settings.API_V1_STR)
app.include_router(auth_router, prefix=settings.API_V1_STR)
app.include_router(admin_router, prefix=settings.API_V1_STR)
app.include_router(companies_router, prefix=settings.API_V1_STR)
app.include_router(applications_router, prefix=settings.API_V1_STR)

@app.get("/")
def root():
    return {
        "message": "Welcome to AI Job Hunt Agent Backend API",
        "docs": "/docs",
        "health": f"{settings.API_V1_STR}/health"
    }

@app.get("/health")
def health():
    return {"status": "ok", "service": settings.PROJECT_NAME, "version": settings.VERSION}


async def background_3x_scheduler():
    """Runs automated job hunt agent at 08:00 AM, 14:00 PM, and 21:00 PM IST daily."""
    import asyncio
    from datetime import datetime
    from zoneinfo import ZoneInfo
    scheduler_tz = ZoneInfo(settings.AGENT_TIMEZONE)
    logger.info("Started 3x-Daily Autonomous Job Hunt Scheduler (08:00, 14:00, 21:00 IST).")
    last_run_slot = None

    while True:
        try:
            now = datetime.now(scheduler_tz)
            current_time_str = now.strftime("%H:%M")
            
            if current_time_str in ["08:00", "14:00", "21:00"] and last_run_slot != current_time_str:
                last_run_slot = current_time_str
                logger.info(f"Triggering scheduled 3x daily job hunt agent run for slot {current_time_str}...")
                from app.core.database import SessionLocal
                from app.agents.job_hunt_agent import job_hunt_agent
                db = SessionLocal()
                try:
                    await job_hunt_agent.run_daily_job_hunt(db=db)
                except Exception as ex:
                    logger.error(f"Scheduled agent run error: {ex}")
                finally:
                    db.close()
            elif current_time_str not in ["08:00", "14:00", "21:00"]:
                last_run_slot = None

        except Exception as e:
            logger.error(f"Background scheduler error: {e}")

        await asyncio.sleep(45)

@app.on_event("startup")
async def startup_event():
    import asyncio
    if settings.ENABLE_BACKGROUND_SCHEDULER:
        asyncio.create_task(background_3x_scheduler())

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host=settings.HOST, port=settings.PORT, reload=settings.DEBUG)
