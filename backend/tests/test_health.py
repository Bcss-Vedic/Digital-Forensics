"""Tests for health check and metrics endpoints."""

from unittest.mock import patch

from fastapi.testclient import TestClient

from app.services.connections import ServiceStatus


def test_liveness_endpoint(client: TestClient) -> None:
    response = client.get("/api/v1/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "alive"}


def test_health_endpoint_all_healthy(client: TestClient) -> None:
    with (
        patch("app.api.v1.health.check_database_connection", return_value=(True, None)),
        patch(
            "app.api.v1.health.check_redis_connection",
            return_value=ServiceStatus(name="redis", healthy=True, detail="PONG"),
        ),
        patch(
            "app.api.v1.health.check_qdrant_connection",
            return_value=ServiceStatus(name="qdrant", healthy=True, detail="readyz OK"),
        ),
        patch(
            "app.api.v1.health.check_ollama_connection",
            return_value=ServiceStatus(name="ollama", healthy=True, detail="available models: 1"),
        ),
    ):
        response = client.get("/api/v1/health")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "healthy"
    assert data["dependencies"]["postgresql"]["healthy"] is True
    assert data["dependencies"]["redis"]["healthy"] is True
    assert data["dependencies"]["qdrant"]["healthy"] is True
    assert data["dependencies"]["ollama"]["healthy"] is True
    assert data["dependencies"]["storage"]["healthy"] is True


def test_health_endpoint_degraded_when_ai_offline(client: TestClient) -> None:
    with (
        patch("app.api.v1.health.check_database_connection", return_value=(True, None)),
        patch(
            "app.api.v1.health.check_redis_connection",
            return_value=ServiceStatus(name="redis", healthy=True, detail="PONG"),
        ),
        patch(
            "app.api.v1.health.check_qdrant_connection",
            return_value=ServiceStatus(name="qdrant", healthy=False, detail="Connection refused"),
        ),
        patch(
            "app.api.v1.health.check_ollama_connection",
            return_value=ServiceStatus(name="ollama", healthy=False, detail="Connection refused"),
        ),
    ):
        response = client.get("/api/v1/health")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "degraded"
    assert data["dependencies"]["qdrant"]["healthy"] is False
    assert data["dependencies"]["ollama"]["healthy"] is False


def test_prometheus_metrics_exposed(client: TestClient) -> None:
    client.get("/api/v1/health/live")
    response = client.get("/metrics")
    assert response.status_code == 200
    assert "http_requests_total" in response.text
