import logging
import asyncio
from typing import Optional, Type, List, Dict
from pydantic import BaseModel

from app.providers.base import AbstractAIProvider
from app.providers.gemini_provider import GeminiProvider
from app.providers.groq_provider import GroqProvider
from app.providers.openrouter_provider import OpenRouterProvider
from app.providers.ollama_provider import OllamaProvider
from app.core.config import settings

logger = logging.getLogger("ai_job_hunt_backend.ai_service")

class AIService:
    """
    Central AI Provider Manager enforcing Rule #2:
    Routes all AI tasks through pluggable providers with automatic primary -> fallback failover and retries.
    """

    def __init__(
        self,
        primary_name: Optional[str] = None,
        fallback_name: Optional[str] = None
    ):
        self.primary_name = (primary_name or settings.AI_PRIMARY_PROVIDER).lower()
        self.fallback_name = (fallback_name or settings.AI_FALLBACK_PROVIDER).lower()

        self._providers: Dict[str, AbstractAIProvider] = {
            "openrouter": OpenRouterProvider(),
            "gemini": GeminiProvider(),
            "groq": GroqProvider(),
            "ollama": OllamaProvider(),
        }

    def get_provider(self, name: str) -> AbstractAIProvider:
        name_lower = name.lower()
        if name_lower not in self._providers:
            raise ValueError(f"Unknown AI Provider name: '{name}'. Available: {list(self._providers.keys())}")
        return self._providers[name_lower]

    async def _execute_with_failover(self, method_name: str, *args, **kwargs):
        primary_provider = self.get_provider(self.primary_name)
        fallback_provider = self.get_provider(self.fallback_name)

        # Attempt 1: Primary Provider with retry
        for attempt in range(1, 3):
            try:
                method = getattr(primary_provider, method_name)
                logger.info(f"Executing '{method_name}' using Primary Provider: {primary_provider.provider_name} (Attempt {attempt})")
                return await method(*args, **kwargs)
            except Exception as e:
                logger.warning(f"Primary AI Provider '{primary_provider.provider_name}' failed (Attempt {attempt}/2): {e}")
                if attempt < 2:
                    await asyncio.sleep(1.0)

        # Attempt 2: Failover to Fallback Provider
        logger.warning(f"Failing over to Fallback AI Provider: {fallback_provider.provider_name}")
        for attempt in range(1, 3):
            try:
                method = getattr(fallback_provider, method_name)
                return await method(*args, **kwargs)
            except Exception as e:
                logger.error(f"Fallback AI Provider '{fallback_provider.provider_name}' failed (Attempt {attempt}/2): {e}")
                if attempt < 2:
                    await asyncio.sleep(1.0)

        raise RuntimeError(
            f"All AI Providers failed for method '{method_name}'. Primary ({self.primary_name}) and Fallback ({self.fallback_name}) were unsuccessful."
        )

    async def generate_text(self, prompt: str, system_instruction: Optional[str] = None) -> str:
        return await self._execute_with_failover("generate_text", prompt, system_instruction=system_instruction)

    async def generate_structured(
        self, prompt: str, response_schema: Type[BaseModel], system_instruction: Optional[str] = None
    ) -> BaseModel:
        return await self._execute_with_failover(
            "generate_structured", prompt, response_schema=response_schema, system_instruction=system_instruction
        )

    async def create_embedding(self, text: str) -> List[float]:
        return await self._execute_with_failover("create_embedding", text)

# Global default AIService instance
ai_service = AIService()
