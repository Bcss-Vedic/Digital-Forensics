"""Health check API endpoints."""

from fastapi import APIRouter

from app.core.config import get_settings
from app.database.session import check_database_connection
from app.schemas.health import DependencyHealth, HealthResponse
from app.services.connections import (
    check_neo4j_connection,
    check_ollama_connection,
    check_qdrant_connection,
    check_redis_connection,
)

router = APIRouter(prefix="/health", tags=["Health"])


@router.get("", response_model=HealthResponse, summary="Platform health and dependency check")
def get_health() -> HealthResponse:
    """Return application liveness and connectivity status for PostgreSQL, Redis, Qdrant, Neo4j, and Ollama."""
    settings = get_settings()

    pg_ok, pg_detail = check_database_connection()
    redis_status = check_redis_connection()
    qdrant_status = check_qdrant_connection()
    neo4j_status = check_neo4j_connection()
    ollama_status = check_ollama_connection()

    storage_ok = settings.storage_root.exists()

    dependencies = {
        "postgresql": DependencyHealth(healthy=pg_ok, detail=pg_detail or "OK"),
        "redis": DependencyHealth(healthy=redis_status.healthy, detail=redis_status.detail),
        "qdrant": DependencyHealth(healthy=qdrant_status.healthy, detail=qdrant_status.detail),
        "neo4j": DependencyHealth(healthy=neo4j_status.healthy, detail=neo4j_status.detail),
        "ollama": DependencyHealth(healthy=ollama_status.healthy, detail=ollama_status.detail),
        "storage": DependencyHealth(
            healthy=storage_ok,
            detail=str(settings.storage_root) if storage_ok else "Storage root missing",
        ),
    }

    core_healthy = pg_ok and redis_status.healthy and storage_ok
    overall_status = "healthy" if all(d.healthy for d in dependencies.values()) else (
        "degraded" if core_healthy else "unhealthy"
    )

    return HealthResponse(
        status=overall_status,
        app_name=settings.app_name,
        version=settings.app_version,
        environment=settings.app_env,
        llm_provider=settings.llm_provider,
        llm_default_model=settings.llm_default_model,
        embedding_model=settings.embedding_model,
        dependencies=dependencies,
    )


@router.get("/live", summary="Simple liveness probe")
def get_liveness() -> dict[str, str]:
    """Return 200 OK if the FastAPI process is responsive."""
    return {"status": "alive"}
