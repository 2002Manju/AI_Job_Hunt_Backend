from pydantic_settings import BaseSettings
from pydantic import field_validator
from typing import List, Optional

class Settings(BaseSettings):
    PROJECT_NAME: str = "AI Job Hunt Agent"
    VERSION: str = "0.1.0"
    API_V1_STR: str = "/api/v1"
    
    # Server configuration
    PORT: int = 8000
    HOST: str = "0.0.0.0"
    DEBUG: bool = False
    CORS_ORIGINS: List[str] = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "https://ai-job-hunt-frontend.vercel.app",
        "https://aijobhuntr.vercel.app",
    ]

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def assemble_cors_origins(cls, v):
        import json
        if isinstance(v, str):
            v_stripped = v.strip()
            if v_stripped.startswith("[") and v_stripped.endswith("]"):
                try:
                    return json.loads(v_stripped)
                except Exception:
                    pass
            return [i.strip() for i in v_stripped.split(",") if i.strip()]
        return v
    
    # Database Configuration
    DATABASE_URL: str = "sqlite:///./ai_job_hunt.db"
    SUPABASE_URL: Optional[str] = None
    SUPABASE_ANON_KEY: Optional[str] = None
    
    # AI Providers
    AI_PRIMARY_PROVIDER: str = "gemini"
    AI_FALLBACK_PROVIDER: str = "openrouter"
    
    GEMINI_API_KEY: Optional[str] = None
    GROQ_API_KEY: Optional[str] = None
    OPENROUTER_API_KEY: Optional[str] = None
    
    OLLAMA_BASE_URL: str = "http://localhost:11434"
    OLLAMA_MODEL: str = "llama3"
    
    # Notifications
    TELEGRAM_BOT_TOKEN: Optional[str] = None
    TELEGRAM_CHAT_ID: Optional[str] = None
    TELEGRAM_NOTIFICATIONS_ENABLED: bool = True
    
    # Job Source API Keys
    RAPIDAPI_KEY: Optional[str] = None

    # Agent Scheduler Settings
    AGENT_TIMEZONE: str = "Asia/Kolkata"
    AGENT_RUN_TIME: str = "08:00"
    MAX_JOB_AGE_DAYS: int = 2
    CRON_SECRET: Optional[str] = None

    # Security & Environment
    SECRET_KEY: Optional[str] = None
    APP_ENV: str = "development"
    AUTH_ALLOW_DEFAULT_USER: bool = True
    ENABLE_BACKGROUND_SCHEDULER: bool = False

    # Browser Automation Settings (Phase 6)
    ENABLE_BROWSER_AUTOMATION: bool = True
    PLAYWRIGHT_HEADLESS: bool = True
    SCREENSHOT_DIR: str = "screenshots"

    class Config:
        env_file = ".env"
        case_sensitive = True
        extra = "ignore"

settings = Settings()
