"""Local AI infrastructure status and benchmark endpoints."""

import time
from typing import Optional

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel

from app.agents.prompts import PromptTemplateConfig, get_prompt_registry
from app.core.config import get_settings
from app.services.ai.embedding_service import MultilingualEmbeddingService
from app.services.ai.llm_gateway import LocalLLMGateway
from app.services.connections import check_ollama_connection, check_qdrant_connection

router = APIRouter(prefix="/ai", tags=["Local AI Infrastructure"])


@router.get("/status")
def get_ai_status() -> dict:
    """Return local LLM gateway, embedding model, and Qdrant status."""
    settings = get_settings()
    ollama = check_ollama_connection()
    qdrant = check_qdrant_connection()
    return {
        "llm_provider": settings.llm_provider,
        "llm_default_model": settings.llm_default_model,
        "llm_vision_model": settings.llm_vision_model,
        "embedding_model": settings.embedding_model,
        "ollama": {"healthy": ollama.healthy, "detail": ollama.detail},
        "qdrant": {"healthy": qdrant.healthy, "detail": qdrant.detail},
    }


@router.post("/benchmark")
def benchmark_local_ai() -> dict:
    """Run a lightweight local embedding & optional LLM latency benchmark."""
    t0 = time.perf_counter()
    emb = MultilingualEmbeddingService()
    vecs = emb.embed_texts(["Forensic test message with code-switching: bhai packet ready"])
    emb_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    llm_result: dict = {"status": "skipped", "detail": "Ollama not reachable"}
    ollama = check_ollama_connection()
    if ollama.healthy:
        try:
            gateway = LocalLLMGateway()
            resp = gateway.generate("Reply with OK.", temperature=0.0)
            llm_result = {
                "status": "ok",
                "model": resp.model_name,
                "latency_ms": round(resp.latency_ms, 2),
            }
        except Exception as exc:
            llm_result = {"status": "error", "detail": str(exc)}

    return {
        "embedding_dimension": len(vecs[0]),
        "embedding_latency_ms": emb_ms,
        "llm_benchmark": llm_result,
    }


class PromptUpdateRequest(BaseModel):
    system_prompt: Optional[str] = None
    user_prompt_template: Optional[str] = None


@router.get("/prompts", response_model=dict[str, PromptTemplateConfig])
def list_agent_prompts() -> dict[str, PromptTemplateConfig]:
    """List all specialist agent prompt templates."""
    return get_prompt_registry().list_all()


@router.put("/prompts/{agent_name}", response_model=PromptTemplateConfig)
def update_agent_prompt(
    agent_name: str, payload: PromptUpdateRequest
) -> PromptTemplateConfig:
    """Dynamically update an agent's system prompt or user prompt template."""
    try:
        return get_prompt_registry().update(
            agent_name=agent_name,
            system_prompt=payload.system_prompt,
            user_prompt_template=payload.user_prompt_template,
        )
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post("/prompts/{agent_name}/reset", response_model=PromptTemplateConfig)
def reset_agent_prompt(agent_name: str) -> PromptTemplateConfig:
    """Reset an agent's prompt template back to its default."""
    try:
        return get_prompt_registry().reset(agent_name)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
