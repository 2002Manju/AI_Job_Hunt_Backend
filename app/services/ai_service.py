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
    Routes all AI tasks through pluggable providers with fast multi-provider failover chain.
    """

    def __init__(
        self,
        primary_name: Optional[str] = None,
        fallback_name: Optional[str] = None
    ):
        self.primary_name = (primary_name or settings.AI_PRIMARY_PROVIDER).lower()
        self.fallback_name = (fallback_name or settings.AI_FALLBACK_PROVIDER).lower()

        self._providers: Dict[str, AbstractAIProvider] = {
            "groq": GroqProvider(),
            "gemini": GeminiProvider(),
            "openrouter": OpenRouterProvider(),
            "ollama": OllamaProvider(),
        }

    def get_provider(self, name: str) -> AbstractAIProvider:
        name_lower = name.lower()
        if name_lower not in self._providers:
            raise ValueError(f"Unknown AI Provider name: '{name}'. Available: {list(self._providers.keys())}")
        return self._providers[name_lower]

    def _get_provider_chain(self) -> List[AbstractAIProvider]:
        """Returns ordered chain of AI providers starting with primary, fallback, and remaining configured providers."""
        chain = []
        ordered_names = [self.primary_name, self.fallback_name, "gemini", "groq", "openrouter", "ollama"]
        seen = set()
        for name in ordered_names:
            if name and name in self._providers and name not in seen:
                chain.append(self._providers[name])
                seen.add(name)
        return chain

    async def _execute_with_failover(self, method_name: str, *args, **kwargs):
        provider_chain = self._get_provider_chain()
        last_error = None

        for provider in provider_chain:
            try:
                method = getattr(provider, method_name)
                logger.info(f"Executing '{method_name}' using AI Provider: {provider.provider_name}")
                return await method(*args, **kwargs)
            except Exception as e:
                last_error = e
                err_msg = str(e).lower()
                logger.warning(f"AI Provider '{provider.provider_name}' failed for '{method_name}': {e}")
                # If rate-limited or out of quota, instantly jump to next provider without sleeping
                if "429" in err_msg or "rate limit" in err_msg or "402" in err_msg or "credits" in err_msg:
                    continue
                await asyncio.sleep(0.2)

        raise RuntimeError(
            f"All AI Providers failed for method '{method_name}'. Errors: {last_error}"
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
