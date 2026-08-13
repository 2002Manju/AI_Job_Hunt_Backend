from abc import ABC, abstractmethod
from typing import Optional, Type, List
from pydantic import BaseModel

class AbstractAIProvider(ABC):
    """
    Abstract base class for pluggable AI Providers (Gemini, OpenRouter, Groq, Ollama).
    Enforces a common interface for text generation, structured JSON extraction, and embeddings.
    """

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Returns the identifier name of the AI Provider."""
        pass

    @abstractmethod
    async def generate_text(self, prompt: str, system_instruction: Optional[str] = None) -> str:
        """Generates raw text response for a given prompt."""
        pass

    @abstractmethod
    async def generate_structured(
        self, prompt: str, response_schema: Type[BaseModel], system_instruction: Optional[str] = None
    ) -> BaseModel:
        """Generates structured data conforming to a Pydantic schema."""
        pass

    @abstractmethod
    async def create_embedding(self, text: str) -> List[float]:
        """Creates a numerical vector embedding for text similarity."""
        pass
