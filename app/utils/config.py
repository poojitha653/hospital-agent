from pydantic_settings import BaseSettings
from functools import lru_cache


class Settings(BaseSettings):
    # ── Database ─────────────────────────────────────────
    database_url: str = "sqlite:///./healthcare.db"

    # ── Redis ────────────────────────────────────────────
    redis_url: str = "redis://localhost:6379/0"
    use_redis: bool = False

    # ── OpenAI API ───────────────────────────────────────
    openai_api_key: str

    # ── Email (SMTP) ─────────────────────────────────────
    email_host: str = ""
    email_port: int = 587
    email_user: str
    email_password: str
    email_from: str = ""

    # ── Twilio SMS ───────────────────────────────────────
    twilio_account_sid: str
    twilio_auth_token: str
    twilio_phone_number: str

    # ── App Environment ──────────────────────────────────
    app_env: str = "development"

    class Config:
        env_file = ".env"
        extra = "ignore"   # ignore extra env vars safely


@lru_cache
def get_settings():
    return Settings()


settings = get_settings()