"""Service connection probes for Redis, Qdrant, Neo4j, and local LLM gateway (Ollama)."""

from dataclasses import dataclass
from typing import Any, Optional

import httpx
import redis
from qdrant_client import QdrantClient

from app.core.config import get_settings


@dataclass(frozen=True)
class ServiceStatus:
    """Health status of an external/local infrastructure dependency."""

    name: str
    healthy: bool
    detail: Optional[str] = None


def check_redis_connection() -> ServiceStatus:
    """Ping Redis server using configured REDIS_URL."""
    settings = get_settings()
    try:
        client = redis.Redis.from_url(settings.redis_url, socket_connect_timeout=2)
        ok = bool(client.ping())
        client.close()
        return ServiceStatus(name="redis", healthy=ok, detail="PONG" if ok else "No response")
    except Exception as exc:
        return ServiceStatus(name="redis", healthy=False, detail=str(exc))


def get_qdrant_client() -> QdrantClient:
    """Create a QdrantClient instance from environment configuration."""
    settings = get_settings()
    return QdrantClient(host=settings.qdrant_host, port=settings.qdrant_port, timeout=3.0)


def check_qdrant_connection() -> ServiceStatus:
    """Check Qdrant HTTP API availability."""
    settings = get_settings()
    try:
        url = f"http://{settings.qdrant_host}:{settings.qdrant_port}/readyz"
        with httpx.Client(timeout=2.0) as client:
            resp = client.get(url)
        if resp.status_code == 200:
            return ServiceStatus(name="qdrant", healthy=True, detail="readyz OK")
        return ServiceStatus(
            name="qdrant", healthy=False, detail=f"HTTP {resp.status_code}"
        )
    except Exception as exc:
        return ServiceStatus(name="qdrant", healthy=False, detail=str(exc))


def check_ollama_connection() -> ServiceStatus:
    """Check local Ollama inference server availability."""
    settings = get_settings()
    try:
        url = f"{settings.ollama_base_url.rstrip('/')}/api/tags"
        with httpx.Client(timeout=2.5) as client:
            resp = client.get(url)
        if resp.status_code == 200:
            data = resp.json()
            models = [m.get("name") for m in data.get("models", []) if m.get("name")]
            return ServiceStatus(
                name="ollama",
                healthy=True,
                detail=f"available models: {len(models)}",
            )
        return ServiceStatus(
            name="ollama", healthy=False, detail=f"HTTP {resp.status_code}"
        )
    except Exception as exc:
        return ServiceStatus(name="ollama", healthy=False, detail=str(exc))


def get_neo4j_driver() -> Any:
    """Create a Neo4j driver instance from environment configuration."""
    from neo4j import GraphDatabase

    settings = get_settings()
    return GraphDatabase.driver(
        settings.neo4j_uri,
        auth=(settings.neo4j_user, settings.neo4j_password),
        connection_timeout=3.0,
    )


def check_neo4j_connection() -> ServiceStatus:
    """Verify Neo4j Bolt connectivity."""
    settings = get_settings()
    try:
        driver = get_neo4j_driver()
        try:
            driver.verify_connectivity()
            return ServiceStatus(name="neo4j", healthy=True, detail=f"Connected ({settings.neo4j_uri})")
        finally:
            driver.close()
    except ImportError:
        return ServiceStatus(name="neo4j", healthy=False, detail="neo4j driver not installed")
    except Exception as exc:
        return ServiceStatus(name="neo4j", healthy=False, detail=str(exc))
