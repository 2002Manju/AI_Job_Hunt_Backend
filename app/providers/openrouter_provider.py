import httpx
import json
import logging
from typing import Optional, Type, List
from pydantic import BaseModel

from app.providers.base import AbstractAIProvider
from app.core.config import settings

logger = logging.getLogger("ai_job_hunt_backend.openrouter")

class OpenRouterProvider(AbstractAIProvider):
    def __init__(self, api_key: Optional[str] = None, model: str = "openrouter/auto"):
        self.api_key = api_key or settings.OPENROUTER_API_KEY
        self.model = model
        self.base_url = "https://openrouter.ai/api/v1/chat/completions"

    @property
    def provider_name(self) -> str:
        return "openrouter"

    async def generate_text(self, prompt: str, system_instruction: Optional[str] = None) -> str:
        if not self.api_key or self.api_key == "your-openrouter-api-key":
            raise ValueError("OpenRouter API Key is missing or invalid.")

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "HTTP-Referer": "http://localhost:3000",
            "X-Title": "AI Job Hunt Agent",
            "Content-Type": "application/json"
        }

        messages = []
        if system_instruction:
            messages.append({"role": "system", "content": system_instruction})
        messages.append({"role": "user", "content": prompt})

        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.2
        }

        async with httpx.AsyncClient(timeout=30.0) as client:
            res = await client.post(self.base_url, headers=headers, json=payload)
            if res.status_code != 200:
                logger.error(f"OpenRouter API Error {res.status_code}: {res.text}")
                raise RuntimeError(f"OpenRouter API returned status {res.status_code}: {res.text}")

            data = res.json()
            return data["choices"][0]["message"]["content"].strip()

    async def generate_structured(
        self, prompt: str, response_schema: Type[BaseModel], system_instruction: Optional[str] = None
    ) -> BaseModel:
        schema_json = json.dumps(response_schema.model_json_schema(), indent=2)
        format_instruction = (
            f"You MUST respond ONLY with a valid JSON object strictly matching this JSON schema:\n{schema_json}\n"
            "Do not include markdown formatting, backticks, or any explanation outside the JSON."
        )

        full_system = f"{system_instruction}\n\n{format_instruction}" if system_instruction else format_instruction
        raw_output = await self.generate_text(prompt, system_instruction=full_system)

        cleaned_output = raw_output.replace("```json", "").replace("```", "").strip()

        try:
            return response_schema.model_validate_json(cleaned_output)
        except Exception as e:
            logger.warning(f"JSON validation failed, retrying with repair prompt: {e}")
            repair_prompt = f"The following JSON failed validation against the schema: {e}\n\nRaw text:\n{cleaned_output}\n\nPlease output ONLY the corrected JSON object:"
            repaired_output = await self.generate_text(repair_prompt, system_instruction=full_system)
            cleaned_repaired = repaired_output.replace("```json", "").replace("```", "").strip()
            return response_schema.model_validate_json(cleaned_repaired)

    async def create_embedding(self, text: str) -> List[float]:
        # Return a normalized vector representation
        import hashlib
        words = text.lower().split()
        vector = [0.0] * 128
        for word in words:
            h = int(hashlib.md5(word.encode()).hexdigest(), 16)
            idx = h % 128
            vector[idx] += 1.0
        norm = sum(v * v for v in vector) ** 0.5 or 1.0
        return [v / norm for v in vector]
