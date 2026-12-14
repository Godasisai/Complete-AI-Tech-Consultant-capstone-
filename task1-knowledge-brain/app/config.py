"""Configuration settings for Task 1: Knowledge Brain."""

from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[2]
TASK1_DIR = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    """Application configuration loaded from environment variables or root .env."""

    model_config = SettingsConfigDict(
        env_file=[str(ROOT_DIR / ".env"), str(TASK1_DIR / ".env")],
        env_file_encoding="utf-8",
        extra="ignore",
    )

    llm_provider: str = "groq"
    groq_api_key: str = ""
    anthropic_api_key: str = ""

    groq_fast_model: str = "openai/gpt-oss-20b"
    groq_smart_model: str = "openai/gpt-oss-120b"
    groq_vision_model: str = "qwen/qwen3.8-27b"

    anthropic_fast_model: str = "claude-haiku-4-5"
    anthropic_smart_model: str = "claude-sonnet-4-5"
    anthropic_vision_model: str = "claude-sonnet-4-5"

    kb_sitemap_url: str = "https://support.brilliantdirectories.com/support/sitemap.xml"
    kb_crawl_delay_sec: float = 0.6
    kb_max_concurrency: int = 2
    kb_daily_sync_hour: int = 2
    kb_embedding_model: str = "BAAI/bge-small-en-v1.5"
    kb_lightweight_embeddings: bool = False
    kb_api_key: str = "dev-local-key"
    kb_require_auth: bool = False

    data_dir: Path = TASK1_DIR / "data"
    db_path: Path = TASK1_DIR / "data" / "task1.db"
    qdrant_path: Path = TASK1_DIR / "data" / "qdrant_db"
    images_dir: Path = TASK1_DIR / "data" / "images"

    port: int = 8001


settings = Settings()
