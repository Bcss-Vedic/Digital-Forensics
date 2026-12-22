"""Tests for ORM metadata registration, config, and Celery baseline task."""

import app.models  # noqa: F401
from app.core.config import get_settings
from app.database.base import Base
from app.workers.celery_app import ping_worker


def test_orm_tables_registered() -> None:
    expected_tables = {
        "roles",
        "users",
        "cases",
        "devices",
        "extractions",
        "evidence_files",
        "evidence_records",
        "processing_jobs",
        "audit_logs",
    }
    assert expected_tables.issubset(set(Base.metadata.tables.keys()))


def test_settings_defaults() -> None:
    settings = get_settings()
    assert settings.api_v1_prefix == "/api/v1"
    assert settings.llm_provider == "ollama"
    assert settings.llm_default_model


def test_celery_ping_task() -> None:
    result = ping_worker.run()
    assert result == {"status": "ok", "worker": "forensics_worker"}
