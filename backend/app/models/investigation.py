"""Investigation findings, terminology candidates, and agent execution audit models."""

import uuid
from typing import Optional

from sqlalchemy import Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.database.types import PortableJSON, PortableUUID


class AgentRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Audit record of every specialist AI agent execution."""

    __tablename__ = "agent_runs"

    case_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    processing_run_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    agent_name: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    model_name: Mapped[str] = mapped_column(String(128), nullable=False)
    prompt_snapshot: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    output_json: Mapped[dict] = mapped_column(PortableJSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="completed", nullable=False)
    limitations: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class Finding(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Traceable, examiner-reviewable investigation finding (Section 9 format)."""

    __tablename__ = "findings"

    case_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    investigation_question: Mapped[str] = mapped_column(Text, nullable=False)
    neutral_observation: Mapped[str] = mapped_column(Text, nullable=False)
    relationship_explanation: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    supporting_evidence_json: Mapped[list] = mapped_column(PortableJSON, default=list, nullable=False)
    contextual_evidence_json: Mapped[list] = mapped_column(PortableJSON, default=list, nullable=False)
    contradictory_evidence_json: Mapped[list] = mapped_column(PortableJSON, default=list, nullable=False)
    exact_source_references_json: Mapped[list] = mapped_column(PortableJSON, default=list, nullable=False)
    alternative_explanations_json: Mapped[list] = mapped_column(PortableJSON, default=list, nullable=False)

    limitations: Mapped[str] = mapped_column(Text, nullable=False, default="")
    model_name: Mapped[str] = mapped_column(String(128), nullable=False)
    agent_name: Mapped[str] = mapped_column(String(128), nullable=False)
    processing_run_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    confidence_indicator: Mapped[str] = mapped_column(String(64), default="moderate", nullable=False)
    validation_status: Mapped[str] = mapped_column(String(32), default="verified", nullable=False)

    examiner_decision: Mapped[str] = mapped_column(
        String(64), default="pending", nullable=False, index=True
    )
    examiner_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class FindingEvidence(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Join table linking findings to specific EvidenceRecord rows."""

    __tablename__ = "finding_evidence"

    finding_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID, ForeignKey("findings.id", ondelete="CASCADE"), nullable=False, index=True
    )
    evidence_record_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID, ForeignKey("evidence_records.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(32), default="supporting", nullable=False)


class TerminologyCandidate(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Contextual terminology, slang, or abbreviation candidate for examiner review."""

    __tablename__ = "terminology_candidates"

    case_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    term: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    language: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    frequency: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    possible_meanings_json: Mapped[list] = mapped_column(PortableJSON, default=list, nullable=False)
    supporting_examples_json: Mapped[list] = mapped_column(PortableJSON, default=list, nullable=False)
    contradicting_examples_json: Mapped[list] = mapped_column(PortableJSON, default=list, nullable=False)
    alternative_interpretations_json: Mapped[list] = mapped_column(PortableJSON, default=list, nullable=False)
    examiner_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    review_status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False, index=True)
    confidence_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
