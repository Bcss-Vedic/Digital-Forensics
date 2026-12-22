"""Agent 11: Evidence Validator Agent.

Verifies that every cited evidence ID and original source reference exists in PostgreSQL
for the target case before any finding is persisted or surfaced to an investigator.
"""

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.evidence import EvidenceRecord
from app.schemas.agents import AgentOutput


class EvidenceValidatorAgent:
    """Validates source traceability and flags unverified claims."""

    agent_name = "evidence_validator_agent"

    def __init__(self) -> None:
        self.settings = get_settings()

    def validate_agent_output(
        self, db: Session, case_id: uuid.UUID, output: AgentOutput
    ) -> tuple[str, list[str]]:
        """Return (validation_status, validation_issues) for an AgentOutput."""
        issues: list[str] = []

        if not output.evidence_ids and not output.original_source_references:
            return "unverified", ["No evidence IDs or original source references were cited."]

        valid_records = db.scalars(
            select(EvidenceRecord).where(EvidenceRecord.case_id == case_id)
        ).all()
        valid_ids = {str(r.id) for r in valid_records}
        valid_source_ids = {r.original_source_record_id for r in valid_records}

        for eid in output.evidence_ids:
            if eid not in valid_ids:
                issues.append(f"Cited evidence_record_id '{eid}' does not exist in case {case_id}.")

        for sref in output.original_source_references:
            if sref not in valid_source_ids:
                issues.append(
                    f"Cited original_source_record_id '{sref}' does not exist in case {case_id}."
                )

        if issues:
            return "unverified", issues
        return "verified", []
