"""Pydantic schemas for system health and dependency readiness."""

from typing import Dict, Optional

from pydantic import BaseModel


class DependencyHealth(BaseModel):
    """Status of a single backend dependency."""

    healthy: bool
    detail: Optional[str] = None


class HealthResponse(BaseModel):
    """Overall platform health response."""

    status: str
    app_name: str
    version: str
    environment: str
    llm_provider: str
    llm_default_model: str
    embedding_model: str
    dependencies: Dict[str, DependencyHealth]
