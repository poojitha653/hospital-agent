"""
app/utils/config.py

Centralised configuration using pydantic-settings.
All secrets come from environment variables or .env file.
NEVER hardcode API keys in source code.
"""

from pydantic_settings import BaseSettings
from functools import lru_cache


class Settings(BaseSettings):
    # ── Database ───────────────────────────────────────
    database_url: str = "sqlite:///./healthcare.db"

    # ── Redis ──────────────────────────────────────────
    redis_url: str = "redis://localhost:6379/0"
    use_redis: bool = False

    # ── OpenAI API (primary LLM) ───────────────────────
    openai_api_key: str = ""

    # ── Email (SMTP) ───────────────────────────────────
    email_host: str = ""
    email_port: int = 587
    email_user: str = ""
    email_password: str = ""
    email_from: str = ""

    # ── Twilio SMS ─────────────────────────────────────
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_phone_number: str = ""

    # ── SendGrid (alternative email) ───────────────────
    sendgrid_api_key: str = ""

    # ── App behaviour ──────────────────────────────────
    app_env: str = "development"
    secret_key: str = "change-in-production"
    max_agent_retries: int = 3
    agent_timeout_seconds: int = 30
    slot_lock_expiry_seconds: int = 30

    class Config:
        env_file = ".env"
        case_sensitive = False


@lru_cache()
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
