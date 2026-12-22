"""LangGraph Investigation Coordinator Workflow orchestrating all specialist agents."""

import operator
import uuid
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy.orm import Session

from app.agents.contact_call_agent.agent import ContactCallAgent
from app.agents.correlation_agent.agent import CorrelationAgent
from app.agents.document_agent.agent import DocumentAgent
from app.agents.entity_event_agent.agent import EntityEventAgent
from app.agents.image_agent.agent import ImageOCRAgent
from app.agents.terminology_agent.agent import ContextualTerminologyAgent
from app.agents.text_agent.agent import TextConversationAgent
from app.agents.validator_agent.agent import EvidenceValidatorAgent
from app.agents.video_agent.agent import VideoAgent
from app.agents.audio_agent.agent import AudioAgent
from app.models.investigation import AgentRun, Finding, FindingEvidence
from app.models.job import AuditLog
from app.schemas.agents import AgentOutput


class InvestigationState(TypedDict, total=False):
    """Shared LangGraph state passed between coordinator, specialist agents, and validator."""

    db: Session
    case_id: uuid.UUID
    question: str
    run_id: str
    route_queue: list[str]
    executed_nodes: Annotated[list[str], operator.add]
    agent_outputs: Annotated[list[AgentOutput], operator.add]
    validated_items: list[tuple[AgentOutput, str, list[str]]]
    findings: list[Finding]


def _coordinator_plan_node(state: InvestigationState) -> dict:
    """Agent 1 (Investigation Coordinator): select specialist agents based on the question."""
    q = state["question"].lower()
    queue = ["text_agent", "terminology_agent"]

    if any(k in q for k in ("image", "photo", "ocr", "audio", "video", "transcript", "document", "pdf", "docx", "xlsx", "invoice", "media", "all")):
        queue.append("multimodal_agent")
    if any(k in q for k in ("contact", "call", "phone", "number", "all")):
        queue.append("contact_call_agent")
    if any(k in q for k in ("correlat", "connect", "graph", "relationship", "entity", "timeline", "all")):
        queue.append("entity_correlation_agent")

    return {"route_queue": queue, "executed_nodes": ["coordinator_plan"]}


def _text_agent_node(state: InvestigationState) -> dict:
    out = TextConversationAgent().analyze(state["db"], state["case_id"], state["question"])
    remaining = [n for n in state.get("route_queue", []) if n != "text_agent"]
    return {
        "agent_outputs": [out],
        "route_queue": remaining,
        "executed_nodes": ["text_agent"],
    }


def _terminology_agent_node(state: InvestigationState) -> dict:
    out = ContextualTerminologyAgent().analyze(state["db"], state["case_id"])
    remaining = [n for n in state.get("route_queue", []) if n != "terminology_agent"]
    return {
        "agent_outputs": [out],
        "route_queue": remaining,
        "executed_nodes": ["terminology_agent"],
    }


def _multimodal_agent_node(state: InvestigationState) -> dict:
    db = state["db"]
    cid = state["case_id"]
    outputs: list[AgentOutput] = []
    outputs.extend(ImageOCRAgent().analyze_case(db, cid))
    outputs.extend(AudioAgent().analyze_case(db, cid))
    outputs.extend(VideoAgent().analyze_case(db, cid))
    outputs.extend(DocumentAgent().analyze_case(db, cid))
    remaining = [n for n in state.get("route_queue", []) if n != "multimodal_agent"]
    return {
        "agent_outputs": outputs,
        "route_queue": remaining,
        "executed_nodes": ["multimodal_agent"],
    }


def _contact_call_agent_node(state: InvestigationState) -> dict:
    out = ContactCallAgent().analyze_case(state["db"], state["case_id"])
    remaining = [n for n in state.get("route_queue", []) if n != "contact_call_agent"]
    return {
        "agent_outputs": [out],
        "route_queue": remaining,
        "executed_nodes": ["contact_call_agent"],
    }


def _entity_correlation_node(state: InvestigationState) -> dict:
    db = state["db"]
    cid = state["case_id"]
    ee_out = EntityEventAgent().extract_for_case(db, cid)
    corr_out = CorrelationAgent().correlate_case(db, cid)
    remaining = [n for n in state.get("route_queue", []) if n != "entity_correlation_agent"]
    return {
        "agent_outputs": [ee_out, corr_out],
        "route_queue": remaining,
        "executed_nodes": ["entity_correlation_agent"],
    }


def _route_next_specialist(state: InvestigationState) -> str:
    queue = state.get("route_queue") or []
    if queue:
        return queue[0]
    return "evidence_validator"


def _evidence_validator_node(state: InvestigationState) -> dict:
    """Agent 11: Verify every cited evidence ID and source reference before persistence."""
    validator = EvidenceValidatorAgent()
    db = state["db"]
    cid = state["case_id"]
    validated: list[tuple[AgentOutput, str, list[str]]] = []

    for agent_out in state.get("agent_outputs", []):
        v_status, issues = validator.validate_agent_output(db, cid, agent_out)
        validated.append((agent_out, v_status, issues))

    return {
        "validated_items": validated,
        "executed_nodes": ["evidence_validator"],
    }


def _persist_findings_node(state: InvestigationState) -> dict:
    """Persist AgentRun audit logs and validated draft Finding rows."""
    db = state["db"]
    cid = state["case_id"]
    question = state["question"]
    run_id = state["run_id"]
    persisted: list[Finding] = []

    for agent_out, validation_status, issues in state.get("validated_items", []):
        limitations = list(agent_out.limitations)
        if issues:
            limitations.extend(issues)

        db.add(
            AgentRun(
                case_id=cid,
                processing_run_id=run_id,
                agent_name=agent_out.agent_name,
                model_name=agent_out.model_name,
                prompt_snapshot=question,
                output_json=agent_out.model_dump(mode="json"),
                status=validation_status,
                limitations="; ".join(limitations),
            )
        )

        finding = Finding(
            case_id=cid,
            investigation_question=question,
            neutral_observation=agent_out.observation,
            relationship_explanation=None,
            supporting_evidence_json=agent_out.supporting_evidence,
            contextual_evidence_json=[],
            contradictory_evidence_json=[],
            exact_source_references_json=agent_out.original_source_references,
            alternative_explanations_json=agent_out.alternative_explanations,
            limitations="; ".join(limitations),
            model_name=agent_out.model_name,
            agent_name=agent_out.agent_name,
            processing_run_id=run_id,
            confidence_indicator=agent_out.confidence,
            validation_status=validation_status,
            examiner_decision="pending",
        )
        db.add(finding)
        db.flush()

        for eid in agent_out.evidence_ids:
            try:
                db.add(
                    FindingEvidence(
                        finding_id=finding.id,
                        evidence_record_id=uuid.UUID(eid),
                        role="supporting",
                    )
                )
            except ValueError:
                continue

        persisted.append(finding)

    db.add(
        AuditLog(
            case_id=cid,
            action="investigation_ask_executed",
            resource_type="investigation_run",
            resource_id=run_id,
            details_json={
                "question": question,
                "executed_nodes": state.get("executed_nodes", []),
                "finding_count": len(persisted),
            },
        )
    )
    db.commit()
    for f in persisted:
        db.refresh(f)

    return {"findings": persisted, "executed_nodes": ["persist_findings"]}


def build_investigation_graph():
    """Compile and return the LangGraph StateGraph for investigation orchestration."""
    graph = StateGraph(InvestigationState)

    graph.add_node("coordinator_plan", _coordinator_plan_node)
    graph.add_node("text_agent", _text_agent_node)
    graph.add_node("terminology_agent", _terminology_agent_node)
    graph.add_node("multimodal_agent", _multimodal_agent_node)
    graph.add_node("contact_call_agent", _contact_call_agent_node)
    graph.add_node("entity_correlation_agent", _entity_correlation_node)
    graph.add_node("evidence_validator", _evidence_validator_node)
    graph.add_node("persist_findings", _persist_findings_node)

    specialist_targets = {
        "text_agent": "text_agent",
        "terminology_agent": "terminology_agent",
        "multimodal_agent": "multimodal_agent",
        "contact_call_agent": "contact_call_agent",
        "entity_correlation_agent": "entity_correlation_agent",
        "evidence_validator": "evidence_validator",
    }

    graph.add_edge(START, "coordinator_plan")
    graph.add_conditional_edges("coordinator_plan", _route_next_specialist, specialist_targets)
    graph.add_conditional_edges("text_agent", _route_next_specialist, specialist_targets)
    graph.add_conditional_edges("terminology_agent", _route_next_specialist, specialist_targets)
    graph.add_conditional_edges("multimodal_agent", _route_next_specialist, specialist_targets)
    graph.add_conditional_edges("contact_call_agent", _route_next_specialist, specialist_targets)
    graph.add_conditional_edges("entity_correlation_agent", _route_next_specialist, specialist_targets)
    graph.add_edge("evidence_validator", "persist_findings")
    graph.add_edge("persist_findings", END)

    return graph.compile()


class InvestigationWorkflow:
    """Facade executing the compiled LangGraph investigation workflow."""

    def __init__(self) -> None:
        self._compiled_graph = build_investigation_graph()

    def run(self, db: Session, case_id: uuid.UUID, question: str) -> tuple[str, list[Finding]]:
        """Execute the compiled LangGraph StateGraph and return (run_id, findings)."""
        run_id = f"run-{uuid.uuid4().hex[:12]}"
        result = self._compiled_graph.invoke(
            {
                "db": db,
                "case_id": case_id,
                "question": question,
                "run_id": run_id,
                "executed_nodes": [],
                "agent_outputs": [],
            }
        )
        return run_id, result.get("findings", [])
