"""Application configuration management."""

from functools import lru_cache
from typing import Optional

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application configuration from environment variables."""

    model_config = SettingsConfigDict(
        env_prefix="MOTORQ_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Server settings
    host: str = "0.0.0.0"
    port: int = 8000

    # Logging
    log_level: str = "INFO"

    # Queue settings
    max_queue_size: int = 100_000
    max_processor_retries: int = 3

    # Packet ordering
    packet_offset_seconds: float = 5.0  # Time to wait before processing (allows late arrivals)

    # Safety and integration settings
    database_url: str = "sqlite+aiosqlite:///./motorq.db"
    max_timestamp_skew_seconds: float = 86_400.0
    max_payload_fields: int = 100
    api_key: str | None = None
    cors_origins: list[str] = ["http://localhost:3000"]
    reload: bool = False


@lru_cache
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings()
