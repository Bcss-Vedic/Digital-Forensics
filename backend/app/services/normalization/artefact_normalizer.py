"""Normalize parsed EvidenceRecord rows into domain artefact tables."""

import re
import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.artefacts import (
    CallLog,
    Contact,
    Conversation,
    Document,
    MediaAsset,
    Message,
    PhoneNumber,
)
from app.models.evidence import EvidenceRecord


def normalize_phone_number(raw: str) -> str:
    """Normalize phone number by stripping whitespace, dashes, and parentheses while keeping leading +."""
    cleaned = raw.strip()
    has_plus = cleaned.startswith("+")
    digits = re.sub(r"\D", "", cleaned)
    return f"+{digits}" if has_plus and digits else digits


class ArtefactNormalizer:
    """Populates normalized artefact tables from EvidenceRecord rows."""

    def normalize_extraction_records(self, db: Session, extraction_id: uuid.UUID) -> dict[str, int]:
        """Idempotently normalize all processed EvidenceRecord rows for an extraction."""
        records = db.scalars(
            select(EvidenceRecord).where(
                EvidenceRecord.extraction_id == extraction_id,
                EvidenceRecord.processing_status == "processed",
            )
        ).all()

        counts = {
            "conversations": 0,
            "messages": 0,
            "contacts": 0,
            "call_logs": 0,
            "media_assets": 0,
            "documents": 0,
        }

        conv_cache: dict[str, Conversation] = {
            c.source_conversation_id: c
            for c in db.scalars(
                select(Conversation).where(Conversation.extraction_id == extraction_id)
            ).all()
        }

        for rec in records:
            meta = rec.raw_metadata_json or {}
            etype = rec.evidence_type.lower()

            if etype in {"message", "sms", "whatsapp_message"}:
                existing_msg = db.scalar(
                    select(Message).where(Message.evidence_record_id == rec.id)
                )
                if existing_msg:
                    continue

                conv_key = str(
                    meta.get("conversation_id")
                    or f"{rec.source_application or 'msg'}:{meta.get('sender', '')}:{meta.get('recipient', '')}"
                )
                conv = conv_cache.get(conv_key)
                if not conv:
                    participants = [
                        p for p in [meta.get("sender"), meta.get("recipient")] if p
                    ]
                    conv = Conversation(
                        case_id=rec.case_id,
                        extraction_id=rec.extraction_id,
                        source_conversation_id=conv_key,
                        source_application=rec.source_application,
                        title=f"{rec.source_application or 'Chat'} ({conv_key})",
                        participants_json=participants,
                        message_count=0,
                    )
                    db.add(conv)
                    db.flush()
                    conv_cache[conv_key] = conv
                    counts["conversations"] += 1

                msg = Message(
                    case_id=rec.case_id,
                    extraction_id=rec.extraction_id,
                    conversation_id=conv.id,
                    evidence_record_id=rec.id,
                    original_source_record_id=rec.original_source_record_id,
                    source_application=rec.source_application,
                    sender=meta.get("sender"),
                    recipient=meta.get("recipient"),
                    body=meta.get("body"),
                    language=meta.get("language"),
                    sent_at_raw=rec.original_timestamp_raw,
                    sent_at_utc=rec.normalized_timestamp_utc,
                    attachments_json=rec.attachment_references_json,
                )
                db.add(msg)
                conv.message_count += 1
                for participant in [meta.get("sender"), meta.get("recipient")]:
                    if participant and participant not in conv.participants_json:
                        conv.participants_json = [*conv.participants_json, participant]
                if rec.normalized_timestamp_utc:
                    if not conv.started_at_utc or rec.normalized_timestamp_utc < conv.started_at_utc:
                        conv.started_at_utc = rec.normalized_timestamp_utc
                    if not conv.ended_at_utc or rec.normalized_timestamp_utc > conv.ended_at_utc:
                        conv.ended_at_utc = rec.normalized_timestamp_utc
                counts["messages"] += 1

            elif etype == "contact":
                existing_cnt = db.scalar(
                    select(Contact).where(Contact.evidence_record_id == rec.id)
                )
                if existing_cnt:
                    continue
                contact = Contact(
                    case_id=rec.case_id,
                    extraction_id=rec.extraction_id,
                    evidence_record_id=rec.id,
                    original_source_record_id=rec.original_source_record_id,
                    display_name=meta.get("name") or meta.get("display_name"),
                    emails_json=meta.get("emails") or [],
                    accounts_json=meta.get("accounts") or [],
                )
                db.add(contact)
                db.flush()
                for raw_num in meta.get("phone_numbers") or []:
                    db.add(
                        PhoneNumber(
                            case_id=rec.case_id,
                            contact_id=contact.id,
                            raw_number=str(raw_num),
                            normalized_number=normalize_phone_number(str(raw_num)),
                        )
                    )
                counts["contacts"] += 1

            elif etype == "call_log":
                existing_call = db.scalar(
                    select(CallLog).where(CallLog.evidence_record_id == rec.id)
                )
                if existing_call:
                    continue
                db.add(
                    CallLog(
                        case_id=rec.case_id,
                        extraction_id=rec.extraction_id,
                        evidence_record_id=rec.id,
                        original_source_record_id=rec.original_source_record_id,
                        direction=str(meta.get("direction") or "unknown"),
                        caller=meta.get("caller"),
                        callee=meta.get("callee"),
                        duration_seconds=meta.get("duration_seconds"),
                        call_time_raw=rec.original_timestamp_raw,
                        call_time_utc=rec.normalized_timestamp_utc,
                    )
                )
                counts["call_logs"] += 1

            elif etype in {"image", "audio", "video"}:
                existing_media = db.scalar(
                    select(MediaAsset).where(MediaAsset.evidence_record_id == rec.id)
                )
                if existing_media:
                    continue
                db.add(
                    MediaAsset(
                        case_id=rec.case_id,
                        extraction_id=rec.extraction_id,
                        evidence_record_id=rec.id,
                        evidence_file_id=rec.evidence_file_id,
                        original_source_record_id=rec.original_source_record_id,
                        media_type=etype,
                        file_reference=rec.original_file_reference,
                        sha256_hash=rec.sha256_hash,
                        metadata_json=meta,
                        recorded_at_utc=rec.normalized_timestamp_utc,
                    )
                )
                counts["media_assets"] += 1

            elif etype == "document":
                existing_doc = db.scalar(
                    select(Document).where(Document.evidence_record_id == rec.id)
                )
                if existing_doc:
                    continue
                file_ref = rec.original_file_reference or meta.get("file_reference")
                ext = Path(file_ref).suffix.lstrip(".").lower() if file_ref else None
                db.add(
                    Document(
                        case_id=rec.case_id,
                        extraction_id=rec.extraction_id,
                        evidence_record_id=rec.id,
                        original_source_record_id=rec.original_source_record_id,
                        file_reference=file_ref,
                        document_type=ext or meta.get("document_type"),
                        title=meta.get("title") or (Path(file_ref).name if file_ref else None),
                        metadata_json=meta,
                    )
                )
                counts["documents"] += 1

        db.flush()
        return counts
