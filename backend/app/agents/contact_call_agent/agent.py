"""Agent 8: Contact and Call Log Specialist Agent."""

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.config import get_settings
from app.models.artefacts import CallLog, Contact
from app.schemas.agents import AgentOutput
from app.services.normalization.artefact_normalizer import normalize_phone_number


class ContactCallAgent:
    """Builds source-backed associations between contacts, phone numbers, and call logs."""

    agent_name = "contact_call_agent"

    def __init__(self) -> None:
        self.settings = get_settings()

    def analyze_case(self, db: Session, case_id: uuid.UUID) -> AgentOutput:
        contacts = db.scalars(
            select(Contact)
            .options(selectinload(Contact.phone_numbers))
            .where(Contact.case_id == case_id)
        ).all()
        calls = db.scalars(select(CallLog).where(CallLog.case_id == case_id)).all()

        phone_to_contacts: dict[str, list[str]] = {}
        evidence_ids: list[str] = []
        source_refs: list[str] = []

        for c in contacts:
            evidence_ids.append(str(c.evidence_record_id))
            source_refs.append(c.original_source_record_id)
            for pn in c.phone_numbers:
                phone_to_contacts.setdefault(pn.normalized_number, []).append(
                    c.display_name or c.original_source_record_id
                )

        matched_calls: list[dict] = []
        for call in calls:
            evidence_ids.append(str(call.evidence_record_id))
            source_refs.append(call.original_source_record_id)
            caller_norm = normalize_phone_number(call.caller or "")
            callee_norm = normalize_phone_number(call.callee or "")
            matched_calls.append(
                {
                    "call_record_id": call.original_source_record_id,
                    "direction": call.direction,
                    "caller": call.caller,
                    "caller_contact_labels": phone_to_contacts.get(caller_norm, []),
                    "callee": call.callee,
                    "callee_contact_labels": phone_to_contacts.get(callee_norm, []),
                    "duration_seconds": call.duration_seconds,
                    "timestamp": call.call_time_raw,
                }
            )

        return AgentOutput(
            case_id=case_id,
            agent_name=self.agent_name,
            evidence_ids=list(dict.fromkeys(evidence_ids)),
            original_source_references=list(dict.fromkeys(source_refs)),
            observation=(
                f"Analyzed {len(contacts)} contact(s) and {len(calls)} call log(s); "
                "matched exact normalized phone numbers."
            ),
            supporting_evidence=matched_calls,
            exact_source_location=list(dict.fromkeys(source_refs)),
            confidence="high",
            model_name="deterministic_identifier_matcher",
            limitations=[
                "A saved contact display name is a device-local label and must not be treated as a verified legal identity."
            ],
            alternative_explanations=[
                "Shared devices, SIM swaps, or spoofing can cause a number to map to a different person."
            ],
        )
