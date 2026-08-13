import httpx
import json
import logging
from typing import Optional, Type, List
from pydantic import BaseModel

from app.providers.base import AbstractAIProvider
from app.core.config import settings

logger = logging.getLogger("ai_job_hunt_backend.gemini")

class GeminiProvider(AbstractAIProvider):
    def __init__(self, api_key: Optional[str] = None, model: str = "gemini-1.5-flash"):
        self.api_key = api_key or settings.GEMINI_API_KEY
        self.model = model

    @property
    def provider_name(self) -> str:
        return "gemini"

    async def generate_text(self, prompt: str, system_instruction: Optional[str] = None) -> str:
        if not self.api_key or self.api_key == "your-gemini-api-key":
            raise ValueError("Gemini API Key is missing or invalid.")

        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent?key={self.api_key}"
        
        contents = []
        if system_instruction:
            contents.append({"role": "user", "parts": [{"text": f"System Instruction: {system_instruction}"}]})
        contents.append({"role": "user", "parts": [{"text": prompt}]})

        payload = {"contents": contents}

        async with httpx.AsyncClient(timeout=30.0) as client:
            res = await client.post(url, json=payload)
            if res.status_code != 200:
                logger.error(f"Gemini API Error {res.status_code}: {res.text}")
                raise RuntimeError(f"Gemini API returned status {res.status_code}: {res.text}")

            data = res.json()
            return data["candidates"][0]["content"]["parts"][0]["text"].strip()

    async def generate_structured(
        self, prompt: str, response_schema: Type[BaseModel], system_instruction: Optional[str] = None
    ) -> BaseModel:
        schema_json = json.dumps(response_schema.model_json_schema(), indent=2)
        format_instruction = (
            f"You MUST respond ONLY with a valid JSON object strictly matching this JSON schema:\n{schema_json}\n"
            "Do not include markdown formatting or extra text."
        )

        full_system = f"{system_instruction}\n\n{format_instruction}" if system_instruction else format_instruction
        raw_output = await self.generate_text(prompt, system_instruction=full_system)
        cleaned = raw_output.replace("```json", "").replace("```", "").strip()

        try:
            return response_schema.model_validate_json(cleaned)
        except Exception as e:
            logger.warning(f"Gemini JSON validation failed: {e}")
            repair_prompt = f"Fix this JSON to strictly match schema:\n{cleaned}"
            repaired = await self.generate_text(repair_prompt, system_instruction=full_system)
            return response_schema.model_validate_json(repaired.replace("```json", "").replace("```", "").strip())

    async def create_embedding(self, text: str) -> List[float]:
        import hashlib
        words = text.lower().split()
        vector = [0.0] * 128
        for word in words:
            h = int(hashlib.md5(word.encode()).hexdigest(), 16)
            vector[h % 128] += 1.0
        norm = sum(v * v for v in vector) ** 0.5 or 1.0
        return [v / norm for v in vector]
