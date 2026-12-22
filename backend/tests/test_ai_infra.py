"""Phase 4 tests: Local LLM Gateway, Multilingual Embeddings, and Case-filtered Qdrant Store."""

import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.services.ai.embedding_service import MultilingualEmbeddingService
from app.services.ai.llm_gateway import LocalLLMGateway
from app.services.search.vector_store import CaseVectorStore


def test_embedding_service_produces_normalized_vectors() -> None:
    svc = MultilingualEmbeddingService()
    vecs = svc.embed_texts(["hello world", "bhai packet ready"])
    assert len(vecs) == 2
    assert len(vecs[0]) == svc.dimension
    assert any(v != 0.0 for v in vecs[0])


def test_llm_gateway_ollama_mock() -> None:
    mock_resp = MagicMock()
    mock_resp.json.return_value = {"message": {"content": '{"status":"ok"}'}}
    mock_resp.raise_for_status.return_value = None

    with patch("httpx.Client.post", return_value=mock_resp):
        gw = LocalLLMGateway()
        parsed, raw = gw.generate_json("Test prompt")
    assert parsed == {"status": "ok"}
    assert raw.provider == "ollama"


def test_qdrant_search_enforces_case_filter() -> None:
    case_id = uuid.uuid4()
    mock_client = MagicMock()
    mock_client.query_points.return_value = SimpleNamespace(
        points=[SimpleNamespace(score=0.92, payload={"case_id": str(case_id), "text": "hit"})]
    )

    with patch("app.services.search.vector_store.get_qdrant_client", return_value=mock_client):
        store = CaseVectorStore()
        results = store.search_case(case_id=case_id, query="packet", limit=5)

    assert len(results) == 1
    assert results[0]["case_id"] == str(case_id)
    call_kwargs = mock_client.query_points.call_args.kwargs
    assert call_kwargs["query_filter"].must[0].match.value == str(case_id)


def test_ai_status_and_benchmark_endpoints(client: TestClient) -> None:
    status_resp = client.get("/api/v1/ai/status")
    assert status_resp.status_code == 200
    assert "llm_default_model" in status_resp.json()

    bench_resp = client.post("/api/v1/ai/benchmark")
    assert bench_resp.status_code == 200
    assert bench_resp.json()["embedding_dimension"] == 768
