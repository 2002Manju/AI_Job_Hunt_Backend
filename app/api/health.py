from fastapi import APIRouter
from app.core.config import settings
import logging

logger = logging.getLogger(__name__)
router = APIRouter()

@router.get("/health", tags=["Health"])
def health_check():
    """
    Health check endpoint returning system status and configuration details.
    """
    logger.info("Health check pinged")
    return {
        "status": "healthy",
        "project": settings.PROJECT_NAME,
        "version": settings.VERSION,
        "primary_ai_provider": settings.AI_PRIMARY_PROVIDER,
        "fallback_ai_provider": settings.AI_FALLBACK_PROVIDER
    }
