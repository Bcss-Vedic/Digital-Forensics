"""Tests for centralized dynamic PromptRegistry and /api/v1/ai/prompts endpoints."""

import pytest
from fastapi.testclient import TestClient

from app.agents.prompts import DEFAULT_AGENT_PROMPTS, get_prompt_registry


def test_prompt_registry_contains_all_agents_and_renders() -> None:
    registry = get_prompt_registry()
    all_prompts = registry.list_all()
    assert len(all_prompts) >= 11
    assert "text_conversation_agent" in all_prompts
    assert "evidence_validator_agent" in all_prompts

    req_vars = {v: f"val_{v}" for v in all_prompts["text_conversation_agent"].required_variables}
    sys_p, user_p = registry.render("text_conversation_agent", **req_vars)
    assert sys_p == DEFAULT_AGENT_PROMPTS["text_conversation_agent"].system_prompt
    for v in req_vars.values():
        assert v in user_p

    with pytest.raises(ValueError, match="Missing template variable"):
        registry.render("text_conversation_agent", question="Only question")


def test_prompt_management_api_update_and_reset(client: TestClient) -> None:
    list_resp = client.get("/api/v1/ai/prompts")
    assert list_resp.status_code == 200
    assert "text_conversation_agent" in list_resp.json()

    upd_resp = client.put(
        "/api/v1/ai/prompts/text_conversation_agent",
        json={"system_prompt": "Custom forensic system prompt."},
    )
    assert upd_resp.status_code == 200
    assert upd_resp.json()["system_prompt"] == "Custom forensic system prompt."

    reset_resp = client.post("/api/v1/ai/prompts/text_conversation_agent/reset")
    assert reset_resp.status_code == 200
    assert (
        reset_resp.json()["system_prompt"]
        == DEFAULT_AGENT_PROMPTS["text_conversation_agent"].system_prompt
    )
