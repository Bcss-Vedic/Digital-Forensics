"""Core application configuration loaded from environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings with environment variable overrides."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Application
    app_name: str = "Local Forensics Investigation Platform"
    app_env: str = "development"
    app_version: str = "0.1.0"
    debug: bool = False
    log_level: str = "INFO"
    api_v1_prefix: str = "/api/v1"
    cors_origins: List[str] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://localhost:3000"]
    )

    # Security
    secret_key: str = "change-me-in-production-use-openssl-rand-hex-32"
    access_token_expire_minutes: int = 60

    # Storage paths
    storage_root: Path = Path("./storage")
    originals_dir: Path = Path("./storage/originals")
    derivatives_dir: Path = Path("./storage/derivatives")
    thumbnails_dir: Path = Path("./storage/thumbnails")
    transcripts_dir: Path = Path("./storage/transcripts")
    reports_dir: Path = Path("./storage/reports")
    manifests_dir: Path = Path("./storage/manifests")

    # PostgreSQL
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "forensics_db"
    postgres_user: str = "forensics_user"
    postgres_password: str = "change-me-postgres-password"
    database_url: str = (
        "postgresql+psycopg://forensics_user:change-me-postgres-password@localhost:5432/forensics_db"
    )

    # Redis & Celery
    redis_host: str = "localhost"
    redis_port: int = 6379
    redis_db: int = 0
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/0"
    celery_result_backend: str = "redis://localhost:6379/1"
    celery_multimodal_queue: str = "forensics.multimodal"

    # Qdrant
    qdrant_host: str = "localhost"
    qdrant_port: int = 6333
    qdrant_collection_prefix: str = "forensics_"

    # Neo4j (Local Knowledge Graph DB)
    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_user: str = "neo4j_user"
    neo4j_password: str = "Bl00dM00n2027"
    neo4j_database: str = "neo4j_db"

    # Local LLM Gateway (Ollama / vLLM)
    llm_provider: str = "ollama"
    ollama_base_url: str = "http://localhost:11434"
    llm_default_model: str = "qwen2.5:7b-instruct"
    llm_vision_model: str = "qwen2.5vl:7b"
    embedding_model: str = "intfloat/multilingual-e5-base"
    llm_request_timeout_seconds: int = 120


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
