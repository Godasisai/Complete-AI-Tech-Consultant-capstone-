"""Configuration settings for Task 3: Meeting to Scope of Work."""

from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[2]
TASK3_DIR = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=[str(ROOT_DIR / ".env"), str(TASK3_DIR / ".env")],
        env_file_encoding="utf-8",
        extra="ignore",
    )

    llm_provider: str = "groq"
    groq_api_key: str = ""
    anthropic_api_key: str = ""

    groq_fast_model: str = "openai/gpt-oss-20b"
    groq_smart_model: str = "openai/gpt-oss-120b"
    anthropic_fast_model: str = "claude-haiku-4-5"
    anthropic_smart_model: str = "claude-sonnet-4-5"

    task1_url: str = "http://localhost:8001"
    kb_api_key: str = "dev-local-key"

    default_hourly_rate: float = 75.0
    default_currency: str = "USD"

    data_dir: Path = TASK3_DIR / "data"
    db_path: Path = TASK3_DIR / "data" / "task3.db"
    port: int = 8003


settings = Settings()
