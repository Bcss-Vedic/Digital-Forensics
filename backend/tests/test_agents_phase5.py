"""Phase 5 tests: Investigation ask workflow, Terminology discovery, Validator, and Examiner review."""

import uuid
from pathlib import Path

from fastapi.testclient import TestClient

from app.agents.validator_agent.agent import EvidenceValidatorAgent
from app.schemas.agents import AgentOutput

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "synthetic_xamn_export.json"


def _setup_case(api_client: TestClient) -> str:
    case_id = api_client.post(
        "/api/v1/cases",
        json={"case_number": "CASE-2026-500", "title": "Phase 5 Agent Test"},
    ).json()["id"]
    ext_id = api_client.post(
        f"/api/v1/cases/{case_id}/extractions",
        data={"extraction_name": "Agent_Fixture"},
        files={"files": ("synthetic_xamn_export.json", FIXTURE_PATH.read_bytes(), "application/json")},
    ).json()["extraction"]["id"]
    api_client.post(f"/api/v1/extractions/{ext_id}/process")
    return case_id


def test_investigation_ask_and_examiner_review(api_client: TestClient) -> None:
    case_id = _setup_case(api_client)

    ask_resp = api_client.post(
        "/api/v1/investigations/ask",
        json={"case_id": case_id, "question": "Summarize conversations and unusual terminology."},
    )
    assert ask_resp.status_code == 200
    data = ask_resp.json()
    assert len(data["findings"]) == 2
    for finding in data["findings"]:
        assert finding["validation_status"] == "verified"
        assert finding["examiner_decision"] == "pending"
        assert len(finding["exact_source_references_json"]) >= 1

    # Terminology candidates populated
    terms = api_client.get(f"/api/v1/terminology?case_id={case_id}").json()
    term_names = {t["term"] for t in terms}
    assert {"bhai", "packet", "ledger"}.issubset(term_names)

    # Examiner review workflow
    finding_id = data["findings"][0]["id"]
    rev_resp = api_client.post(
        f"/api/v1/findings/{finding_id}/review",
        json={"decision": "accepted", "examiner_notes": "Verified against XAMN-MSG-0001."},
    )
    assert rev_resp.status_code == 200
    assert rev_resp.json()["examiner_decision"] == "accepted"


def test_validator_flags_fabricated_evidence_id(db_session) -> None:
    validator = EvidenceValidatorAgent()
    fake_output = AgentOutput(
        case_id=uuid.uuid4(),
        agent_name="test_agent",
        evidence_ids=[str(uuid.uuid4())],
        original_source_references=["FABRICATED-ID-999"],
        observation="Fabricated claim",
        model_name="test-model",
    )
    status, issues = validator.validate_agent_output(db_session, fake_output.case_id, fake_output)
    assert status == "unverified"
    assert len(issues) == 2


def test_langgraph_routes_all_specialist_agents(api_client: TestClient) -> None:
    case_id = _setup_case(api_client)
    ask_resp = api_client.post(
        "/api/v1/investigations/ask",
        json={
            "case_id": case_id,
            "question": "Analyze all images, documents, calls, and relationships in this case.",
        },
    )
    assert ask_resp.status_code == 200
    agents_executed = {f["agent_name"] for f in ask_resp.json()["findings"]}
    assert {
        "text_conversation_agent",
        "contextual_terminology_agent",
        "image_ocr_agent",
        "document_agent",
        "contact_call_agent",
        "entity_event_agent",
        "correlation_agent",
    }.issubset(agents_executed)
