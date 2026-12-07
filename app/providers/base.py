from abc import ABC, abstractmethod
import json
import logging
import re
from typing import Optional, Type, List
from pydantic import BaseModel, ValidationError

logger = logging.getLogger("ai_job_hunt_backend.providers.base")


def strip_markdown_json(raw_text: str) -> str:
    """Remove markdown code fences around JSON output."""
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    return text.replace("```json", "").replace("```", "").strip()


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

    async def generate_structured_with_repair(
        self,
        prompt: str,
        response_schema: Type[BaseModel],
        system_instruction: Optional[str] = None,
    ) -> BaseModel:
        """Generate structured JSON with at most one repair attempt on JSON or schema validation failure."""
        schema_json = json.dumps(response_schema.model_json_schema(), indent=2)
        format_instruction = (
            f"You MUST respond ONLY with a valid JSON object strictly matching this JSON schema:\n{schema_json}\n"
            "Do not include markdown formatting, backticks, or any explanation outside the JSON."
        )
        full_system = (
            f"{system_instruction}\n\n{format_instruction}"
            if system_instruction
            else format_instruction
        )

        raw_output = await self.generate_text(prompt, system_instruction=full_system)
        cleaned_output = strip_markdown_json(raw_output)

        try:
            parsed_obj = json.loads(cleaned_output)
            return response_schema.model_validate(parsed_obj)
        except (json.JSONDecodeError, ValidationError, ValueError) as exc:
            logger.warning(
                f"{self.provider_name} JSON validation failed; attempting single repair: {exc}"
            )
            repair_prompt = (
                f"The following JSON failed validation against the schema: {exc}\n\n"
                f"Raw text:\n{cleaned_output}\n\n"
                "Please output ONLY the corrected JSON object:"
            )
            repaired_output = await self.generate_text(repair_prompt, system_instruction=full_system)
            cleaned_repaired = strip_markdown_json(repaired_output)
            repaired_obj = json.loads(cleaned_repaired)
            return response_schema.model_validate(repaired_obj)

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
