from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from typing import Optional

from app.services.ai_service import ai_service
from app.core.config import settings
from app.core.security import require_admin
from app.models.user import User

router = APIRouter(prefix="/ai", tags=["ai"])

class AITestRequest(BaseModel):
    prompt: Optional[str] = "Briefly introduce yourself as the AI Job Hunt Agent in 2 sentences."
    provider: Optional[str] = None

class AITestResponse(BaseModel):
    status: str
    primary_provider: str
    fallback_provider: str
    used_provider: str
    response_text: str

@router.post("/test", response_model=AITestResponse)
async def test_ai_provider(
    body: AITestRequest,
    admin_user: User = Depends(require_admin),
):
    prompt = body.prompt or "Briefly introduce yourself as the AI Job Hunt Agent in 2 sentences."
    
    target_provider = body.provider.strip().lower() if (body.provider and body.provider.strip() != "string") else None
    
    try:
        if target_provider:
            provider_inst = ai_service.get_provider(target_provider)
            output = await provider_inst.generate_text(prompt)
            used_provider = provider_inst.provider_name
        else:
            output = await ai_service.generate_text(prompt)
            used_provider = settings.AI_PRIMARY_PROVIDER

        return {
            "status": "success",
            "primary_provider": settings.AI_PRIMARY_PROVIDER,
            "fallback_provider": settings.AI_FALLBACK_PROVIDER,
            "used_provider": used_provider,
            "response_text": output
        }
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"AI Provider execution failed: {str(e)}"
        )
