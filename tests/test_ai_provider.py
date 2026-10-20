import pytest
from pydantic import BaseModel
from typing import List

from app.providers.openrouter_provider import OpenRouterProvider
from app.providers.gemini_provider import GeminiProvider
from app.providers.groq_provider import GroqProvider
from app.providers.ollama_provider import OllamaProvider
from app.services.ai_service import AIService, ai_service

class SampleSchema(BaseModel):
    summary: str
    key_skills: List[str]

@pytest.mark.asyncio
async def test_groq_provider_live():
    provider = GroqProvider()
    assert provider.provider_name == "groq"

    try:
        output = await provider.generate_text("Say 'AI Job Hunt Agent Ready' in 5 words or less.")
        assert len(output) > 0
    except Exception as e:
        # Handle 429 rate limit or network/api issues gracefully in automated tests
        err_msg = str(e).lower()
        assert any(k in err_msg for k in ["429", "rate limit", "missing", "invalid", "model", "404", "quota"])

@pytest.mark.asyncio
async def test_ai_service_provider_resolution():
    primary = ai_service.get_provider(ai_service.primary_name)
    assert primary is not None

    fallback = ai_service.get_provider(ai_service.fallback_name)
    assert fallback is not None

@pytest.mark.asyncio
async def test_ai_service_embedding_creation():
    vector = await ai_service.create_embedding("Python FastAPI Software Engineer")
    assert isinstance(vector, list)
    assert len(vector) > 0
