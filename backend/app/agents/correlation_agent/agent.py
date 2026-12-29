"""Agent 10: Evidence Correlation Specialist Agent."""

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models.artefacts import CallLog, Contact, Document, DocumentPage, MediaAsset, Message
from app.models.graph import EntityRelationship
from app.schemas.agents import AgentOutput
from app.services.graph.entity_patterns import extract_financial_identifiers
from app.services.graph.graph_engine import KnowledgeGraphEngine
from app.services.normalization.artefact_normalizer import normalize_phone_number


_FIN_REL_MAP = {
    "upi_id": ("upi", "mentions_upi"),
    "ifsc_code": ("ifsc", "mentions_ifsc"),
    "txn_ref": ("txn", "mentions_transaction"),
    "bank_account": ("bank_acct", "mentions_bank_account"),
}


class CorrelationAgent:
    """Connects evidence across artefact types with explicit provenance and method."""

    agent_name = "correlation_agent"

    def _add_rel(
        self,
        db: Session,
        case_id: uuid.UUID,
        source_node: str,
        target_node: str,
        relationship_type: str,
        evidence_ids: list[str],
        explanation: str,
        method_used: str,
        confidence: str,
        is_explicit: bool,
    ) -> None:
        existing = db.scalar(
            select(EntityRelationship).where(
                EntityRelationship.case_id == case_id,
                EntityRelationship.source_node == source_node,
                EntityRelationship.target_node == target_node,
                EntityRelationship.relationship_type == relationship_type,
            )
        )
        if existing:
            return
        db.add(
            EntityRelationship(
                case_id=case_id,
                source_node=source_node,
                target_node=target_node,
                relationship_type=relationship_type,
                supporting_evidence_ids_json=evidence_ids,
                explanation=explanation,
                method_used=method_used,
                confidence=confidence,
                is_explicit=is_explicit,
                review_status="pending",
            )
        )

    def correlate_case(self, db: Session, case_id: uuid.UUID) -> AgentOutput:
        messages = db.scalars(select(Message).where(Message.case_id == case_id)).all()
        media_assets = db.scalars(select(MediaAsset).where(MediaAsset.case_id == case_id)).all()
        docs = db.scalars(select(Document).where(Document.case_id == case_id)).all()
        contacts = db.scalars(
            select(Contact).options(selectinload(Contact.phone_numbers)).where(Contact.case_id == case_id)
        ).all()
        calls = db.scalars(select(CallLog).where(CallLog.case_id == case_id)).all()

        media_by_ref = {m.file_reference: m for m in media_assets if m.file_reference}
        doc_by_ref = {d.file_reference: d for d in docs if d.file_reference}
        rel_count = 0

        # 1. Explicit attachment links (Message -> Media / Document)
        for msg in messages:
            msg_node = f"msg:{msg.original_source_record_id}"
            if msg.sender:
                self._add_rel(
                    db,
                    case_id,
                    f"phone:{normalize_phone_number(msg.sender)}",
                    msg_node,
                    "sent_message",
                    [str(msg.evidence_record_id)],
                    f"Phone number {msg.sender} sent message {msg.original_source_record_id}.",
                    "exact_identifier_match",
                    "high",
                    True,
                )
                rel_count += 1
            if msg.recipient:
                self._add_rel(
                    db,
                    case_id,
                    msg_node,
                    f"phone:{normalize_phone_number(msg.recipient)}",
                    "addressed_to_number",
                    [str(msg.evidence_record_id)],
                    f"Message {msg.original_source_record_id} was addressed to {msg.recipient}.",
                    "exact_identifier_match",
                    "high",
                    True,
                )
                rel_count += 1
            for ent_type, ent_val in extract_financial_identifiers(msg.body):
                prefix, rel_type = _FIN_REL_MAP[ent_type]
                self._add_rel(
                    db,
                    case_id,
                    msg_node,
                    f"{prefix}:{ent_val}",
                    rel_type,
                    [str(msg.evidence_record_id)],
                    f"Message {msg.original_source_record_id} explicitly mentions {ent_type} '{ent_val}'.",
                    "explicit_identifier_extraction",
                    "high",
                    True,
                )
                rel_count += 1
            for att_ref in msg.attachments_json:
                if att_ref in media_by_ref:
                    ma = media_by_ref[att_ref]
                    self._add_rel(
                        db,
                        case_id,
                        msg_node,
                        f"media:{ma.original_source_record_id}",
                        "attached_media",
                        [str(msg.evidence_record_id), str(ma.evidence_record_id)],
                        f"Message {msg.original_source_record_id} explicitly references attachment '{att_ref}'.",
                        "explicit_attachment_relationship",
                        "high",
                        True,
                    )
                    rel_count += 1
                if att_ref in doc_by_ref:
                    d = doc_by_ref[att_ref]
                    self._add_rel(
                        db,
                        case_id,
                        msg_node,
                        f"doc:{d.original_source_record_id}",
                        "attached_document",
                        [str(msg.evidence_record_id), str(d.evidence_record_id)],
                        f"Message {msg.original_source_record_id} explicitly references document '{att_ref}'.",
                        "explicit_attachment_relationship",
                        "high",
                        True,
                    )
                    rel_count += 1

        # 2. Contact <-> Phone number exact association (candidate label, never verified identity)
        for cnt in contacts:
            cnt_node = f"contact:{cnt.display_name or cnt.original_source_record_id}"
            for pn in cnt.phone_numbers:
                self._add_rel(
                    db,
                    case_id,
                    cnt_node,
                    f"phone:{pn.normalized_number}",
                    "has_saved_number",
                    [str(cnt.evidence_record_id)],
                    f"Device contact '{cnt.display_name}' lists phone number {pn.normalized_number} (device-local label, not verified identity).",
                    "exact_identifier_match",
                    "moderate",
                    True,
                )
                rel_count += 1

        # 3. Phone number <-> Call log
        for cl in calls:
            call_node = f"call:{cl.original_source_record_id}"
            if cl.caller:
                self._add_rel(
                    db,
                    case_id,
                    f"phone:{normalize_phone_number(cl.caller)}",
                    call_node,
                    "initiated_call",
                    [str(cl.evidence_record_id)],
                    f"Number {cl.caller} appears as caller in {cl.original_source_record_id}.",
                    "exact_identifier_match",
                    "high",
                    True,
                )
                rel_count += 1
            if cl.callee:
                self._add_rel(
                    db,
                    case_id,
                    call_node,
                    f"phone:{normalize_phone_number(cl.callee)}",
                    "received_call",
                    [str(cl.evidence_record_id)],
                    f"Number {cl.callee} appears as callee in {cl.original_source_record_id}.",
                    "exact_identifier_match",
                    "high",
                    True,
                )
                rel_count += 1

        # 4. Media OCR & Document pages -> financial identifier relationships
        for ma in media_assets:
            for ent_type, ent_val in extract_financial_identifiers(ma.ocr_text):
                prefix, rel_type = _FIN_REL_MAP[ent_type]
                self._add_rel(
                    db,
                    case_id,
                    f"media:{ma.original_source_record_id}",
                    f"{prefix}:{ent_val}",
                    rel_type,
                    [str(ma.evidence_record_id)],
                    f"Media OCR for {ma.original_source_record_id} contains {ent_type} '{ent_val}'.",
                    "ocr_identifier_extraction",
                    "moderate",
                    True,
                )
                rel_count += 1

        doc_map = {d.id: d for d in docs}
        pages = db.scalars(select(DocumentPage).where(DocumentPage.case_id == case_id)).all()
        for pg in pages:
            doc = doc_map.get(pg.document_id)
            if not doc:
                continue
            for ent_type, ent_val in extract_financial_identifiers(pg.extracted_text):
                prefix, rel_type = _FIN_REL_MAP[ent_type]
                self._add_rel(
                    db,
                    case_id,
                    f"doc:{doc.original_source_record_id}",
                    f"{prefix}:{ent_val}",
                    rel_type,
                    [str(doc.evidence_record_id)],
                    f"Document {doc.original_source_record_id} (page {pg.page_number}) mentions {ent_type} '{ent_val}'.",
                    "document_identifier_extraction",
                    "high",
                    True,
                )
                rel_count += 1

        db.flush()
        KnowledgeGraphEngine().sync_case_to_neo4j(db, case_id)
        return AgentOutput(
            case_id=case_id,
            agent_name=self.agent_name,
            observation=f"Constructed {rel_count} provenance-backed evidence relationship(s).",
            confidence="high",
            model_name="deterministic_correlation_engine",
            limitations=[
                "Nearby timestamps alone are never used to establish a confirmed relationship.",
                "Contact names are device-local labels, not verified legal identities.",
            ],
        )
