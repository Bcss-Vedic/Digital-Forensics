"""Agent 9: Entity and Event Extraction Specialist Agent."""

import re
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.artefacts import CallLog, Contact, Document, DocumentPage, MediaAsset, Message
from app.models.graph import Entity, Event
from app.schemas.agents import AgentOutput
from app.services.graph.entity_patterns import extract_financial_identifiers
from app.services.normalization.artefact_normalizer import normalize_phone_number


class EntityEventAgent:
    """Extracts source-backed entities and timestamp-typed timeline events."""

    agent_name = "entity_event_agent"

    def __init__(self) -> None:
        self.settings = get_settings()

    def _upsert_entity(
        self,
        db: Session,
        case_id: uuid.UUID,
        entity_type: str,
        canonical_value: str,
        display_label: str,
        evidence_id: str,
        confidence: str = "high",
    ) -> None:
        existing = db.scalar(
            select(Entity).where(
                Entity.case_id == case_id,
                Entity.entity_type == entity_type,
                Entity.canonical_value == canonical_value,
            )
        )
        if existing:
            if evidence_id not in existing.source_evidence_ids_json:
                existing.source_evidence_ids_json = [*existing.source_evidence_ids_json, evidence_id]
            return
        db.add(
            Entity(
                case_id=case_id,
                entity_type=entity_type,
                canonical_value=canonical_value,
                display_label=display_label,
                source_evidence_ids_json=[evidence_id],
                confidence=confidence,
            )
        )

    def extract_for_case(self, db: Session, case_id: uuid.UUID) -> AgentOutput:
        evidence_ids: list[str] = []
        source_refs: list[str] = []

        # 1. Messages -> phone/identifier entities + message_sent_time events
        messages = db.scalars(select(Message).where(Message.case_id == case_id)).all()
        for m in messages:
            eid = str(m.evidence_record_id)
            evidence_ids.append(eid)
            source_refs.append(m.original_source_record_id)
            for party in (m.sender, m.recipient):
                if party:
                    self._upsert_entity(
                        db, case_id, "phone_number", normalize_phone_number(party), party, eid
                    )
            if m.body:
                for loc_match in re.findall(r"\b(?:Sector\s+\d+|warehouse|metro\s+gate\s+\d+)\b", m.body, re.I):
                    self._upsert_entity(db, case_id, "location", loc_match.lower(), loc_match, eid, "moderate")
                for ent_type, ent_val in extract_financial_identifiers(m.body):
                    self._upsert_entity(db, case_id, ent_type, ent_val, ent_val, eid, "high")

            existing_ev = db.scalar(
                select(Event).where(
                    Event.case_id == case_id,
                    Event.evidence_record_id == m.evidence_record_id,
                    Event.timestamp_type == "message_sent_time",
                )
            )
            if not existing_ev and m.sent_at_utc:
                db.add(
                    Event(
                        case_id=case_id,
                        event_type="message",
                        timestamp_type="message_sent_time",
                        timestamp_raw=m.sent_at_raw,
                        timestamp_utc=m.sent_at_utc,
                        description=f"{m.source_application or 'Message'}: {m.sender} -> {m.recipient}: {(m.body or '')[:120]}",
                        evidence_record_id=m.evidence_record_id,
                        original_source_record_id=m.original_source_record_id,
                    )
                )

        # 2. Contacts -> person_label (explicitly marked as saved label) + emails
        contacts = db.scalars(select(Contact).where(Contact.case_id == case_id)).all()
        for c in contacts:
            eid = str(c.evidence_record_id)
            evidence_ids.append(eid)
            source_refs.append(c.original_source_record_id)
            if c.display_name:
                self._upsert_entity(
                    db, case_id, "contact_label", c.display_name, c.display_name, eid, "moderate"
                )
            for email in c.emails_json:
                self._upsert_entity(db, case_id, "email", str(email).lower(), str(email), eid, "high")

        # 3. CallLogs -> call_time events
        calls = db.scalars(select(CallLog).where(CallLog.case_id == case_id)).all()
        for cl in calls:
            eid = str(cl.evidence_record_id)
            evidence_ids.append(eid)
            source_refs.append(cl.original_source_record_id)
            existing_ev = db.scalar(
                select(Event).where(
                    Event.case_id == case_id,
                    Event.evidence_record_id == cl.evidence_record_id,
                    Event.timestamp_type == "call_time",
                )
            )
            if not existing_ev and cl.call_time_utc:
                db.add(
                    Event(
                        case_id=case_id,
                        event_type="call",
                        timestamp_type="call_time",
                        timestamp_raw=cl.call_time_raw,
                        timestamp_utc=cl.call_time_utc,
                        description=f"{cl.direction.upper()} call: {cl.caller} -> {cl.callee} ({cl.duration_seconds or 0}s)",
                        evidence_record_id=cl.evidence_record_id,
                        original_source_record_id=cl.original_source_record_id,
                    )
                )

        # 4. Media -> media_recording_time events + OCR financial entities
        media = db.scalars(select(MediaAsset).where(MediaAsset.case_id == case_id)).all()
        for ma in media:
            for ent_type, ent_val in extract_financial_identifiers(ma.ocr_text):
                self._upsert_entity(
                    db, case_id, ent_type, ent_val, ent_val, str(ma.evidence_record_id), "moderate"
                )
            existing_ev = db.scalar(
                select(Event).where(
                    Event.case_id == case_id,
                    Event.evidence_record_id == ma.evidence_record_id,
                    Event.timestamp_type == "media_recording_time",
                )
            )
            if not existing_ev and ma.recorded_at_utc:
                db.add(
                    Event(
                        case_id=case_id,
                        event_type=ma.media_type,
                        timestamp_type="media_recording_time",
                        timestamp_raw=ma.recorded_at_utc.isoformat(),
                        timestamp_utc=ma.recorded_at_utc,
                        description=f"Media ({ma.media_type}): {ma.file_reference or ma.original_source_record_id}",
                        evidence_record_id=ma.evidence_record_id,
                        original_source_record_id=ma.original_source_record_id,
                    )
                )

        # 5. Documents -> entities + extracted financial identifiers
        docs = db.scalars(select(Document).where(Document.case_id == case_id)).all()
        doc_map = {d.id: d for d in docs}
        for d in docs:
            self._upsert_entity(
                db, case_id, "document", d.file_reference or d.original_source_record_id, d.title or d.original_source_record_id, str(d.evidence_record_id), "high"
            )
        pages = db.scalars(select(DocumentPage).where(DocumentPage.case_id == case_id)).all()
        for pg in pages:
            doc = doc_map.get(pg.document_id)
            if not doc:
                continue
            for ent_type, ent_val in extract_financial_identifiers(pg.extracted_text):
                self._upsert_entity(
                    db, case_id, ent_type, ent_val, ent_val, str(doc.evidence_record_id), "high"
                )

        db.flush()
        return AgentOutput(
            case_id=case_id,
            agent_name=self.agent_name,
            evidence_ids=list(dict.fromkeys(evidence_ids)),
            original_source_references=list(dict.fromkeys(source_refs)),
            observation="Extracted source-backed entities and timestamp-typed timeline events.",
            exact_source_location=list(dict.fromkeys(source_refs)),
            confidence="high",
            model_name="deterministic_entity_event_extractor",
            limitations=["Entities are never merged solely on similar names."],
        )
