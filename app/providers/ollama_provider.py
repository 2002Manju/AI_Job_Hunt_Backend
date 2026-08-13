import httpx
import json
import logging
from typing import Optional, Type, List
from pydantic import BaseModel

from app.providers.base import AbstractAIProvider
from app.core.config import settings

logger = logging.getLogger("ai_job_hunt_backend.ollama")

class OllamaProvider(AbstractAIProvider):
    def __init__(self, base_url: Optional[str] = None, model: Optional[str] = None):
        self.base_url = (base_url or settings.OLLAMA_BASE_URL).rstrip("/")
        self.model = model or settings.OLLAMA_MODEL

    @property
    def provider_name(self) -> str:
        return "ollama"

    async def generate_text(self, prompt: str, system_instruction: Optional[str] = None) -> str:
        url = f"{self.base_url}/api/generate"
        payload = {
            "model": self.model,
            "prompt": prompt,
            "stream": False,
        }
        if system_instruction:
            payload["system"] = system_instruction

        async with httpx.AsyncClient(timeout=60.0) as client:
            res = await client.post(url, json=payload)
            if res.status_code != 200:
                logger.error(f"Ollama API Error {res.status_code}: {res.text}")
                raise RuntimeError(f"Ollama API returned status {res.status_code}: {res.text}")

            data = res.json()
            return data.get("response", "").strip()

    async def generate_structured(
        self, prompt: str, response_schema: Type[BaseModel], system_instruction: Optional[str] = None
    ) -> BaseModel:
        schema_json = json.dumps(response_schema.model_json_schema(), indent=2)
        format_instruction = f"Output ONLY valid JSON matching schema:\n{schema_json}"
        full_system = f"{system_instruction}\n\n{format_instruction}" if system_instruction else format_instruction
        raw_output = await self.generate_text(prompt, system_instruction=full_system)
        cleaned = raw_output.replace("```json", "").replace("```", "").strip()
        return response_schema.model_validate_json(cleaned)

    async def create_embedding(self, text: str) -> List[float]:
        import hashlib
        words = text.lower().split()
        vector = [0.0] * 128
        for word in words:
            h = int(hashlib.md5(word.encode()).hexdigest(), 16)
            vector[h % 128] += 1.0
        norm = sum(v * v for v in vector) ** 0.5 or 1.0
        return [v / norm for v in vector]
