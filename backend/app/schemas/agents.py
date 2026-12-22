"""Structured JSON-compatible schemas for all specialist AI agents and findings."""

import uuid
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field


class AgentOutput(BaseModel):
    """Standard structured output required from every specialist AI agent."""

    case_id: uuid.UUID
    agent_name: str
    evidence_ids: list[str] = Field(default_factory=list)
    original_source_references: list[str] = Field(default_factory=list)
    observation: str
    supporting_evidence: list[dict[str, Any]] = Field(default_factory=list)
    exact_source_location: list[str] = Field(default_factory=list)
    confidence: str = "moderate"
    model_name: str
    processing_status: str = "completed"
    limitations: list[str] = Field(default_factory=list)
    alternative_explanations: list[str] = Field(default_factory=list)
    review_status: str = "pending"


class InvestigationAskRequest(BaseModel):
    """Request payload for asking an investigation question."""

    case_id: uuid.UUID
    question: str = Field(..., min_length=3, max_length=2000)


class FindingReviewRequest(BaseModel):
    """Examiner decision payload for reviewing an AI finding."""

    decision: str = Field(
        ...,
        pattern="^(pending|accepted|rejected|amended|further_examination_required)$",
    )
    examiner_notes: Optional[str] = None
    amended_observation: Optional[str] = None


class FindingResponse(BaseModel):
    """Traceable Finding response schema (Section 9 format)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    case_id: uuid.UUID
    investigation_question: str
    neutral_observation: str
    relationship_explanation: Optional[str]
    supporting_evidence_json: list[Any]
    contextual_evidence_json: list[Any]
    contradictory_evidence_json: list[Any]
    exact_source_references_json: list[Any]
    alternative_explanations_json: list[Any]
    limitations: str
    model_name: str
    agent_name: str
    processing_run_id: str
    confidence_indicator: str
    validation_status: str
    examiner_decision: str
    examiner_notes: Optional[str]


class TerminologyCreateRequest(BaseModel):
    """Investigator request to add or update a case-specific terminology candidate."""

    case_id: uuid.UUID
    term: str = Field(..., min_length=1, max_length=255)
    language: Optional[str] = None
    possible_meanings: list[str] = Field(default_factory=list)
    supporting_examples: list[dict[str, Any]] = Field(default_factory=list)
    alternative_interpretations: list[str] = Field(default_factory=list)
    examiner_notes: Optional[str] = None
    review_status: str = Field(default="pending", pattern="^(pending|accepted|rejected)$")


class TerminologyResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    case_id: uuid.UUID
    term: str
    language: Optional[str]
    frequency: int
    possible_meanings_json: list[Any]
    supporting_examples_json: list[Any]
    contradicting_examples_json: list[Any]
    alternative_interpretations_json: list[Any]
    examiner_notes: Optional[str]
    review_status: str
    confidence_score: Optional[float]
