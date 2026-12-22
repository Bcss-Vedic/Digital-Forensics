"""Evidence Explorer and exact keyword search REST API endpoints."""

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import String, cast, or_, select
from sqlalchemy.orm import Session, selectinload

from app.database.session import get_db
from app.models.artefacts import (
    CallLog,
    Contact,
    Conversation,
    Document,
    MediaAsset,
    Message,
)
from app.models.evidence import EvidenceRecord
from app.schemas.artefacts import (
    CallLogResponse,
    ContactResponse,
    ConversationDetailResponse,
    ConversationResponse,
    DocumentResponse,
    EvidenceRecordResponse,
    MediaAssetResponse,
)

router = APIRouter(tags=["Evidence Explorer"])


@router.get("/evidence", response_model=list[EvidenceRecordResponse])
def list_evidence(
    case_id: uuid.UUID = Query(..., description="Case ID filter (mandatory for case isolation)"),
    extraction_id: Optional[uuid.UUID] = Query(default=None),
    evidence_type: Optional[str] = Query(default=None),
    processing_status: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None, description="Exact keyword / identifier search"),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> list[EvidenceRecord]:
    """Browse and search evidence records scoped to a case."""
    stmt = select(EvidenceRecord).where(EvidenceRecord.case_id == case_id)
    if extraction_id:
        stmt = stmt.where(EvidenceRecord.extraction_id == extraction_id)
    if evidence_type:
        stmt = stmt.where(EvidenceRecord.evidence_type == evidence_type)
    if processing_status:
        stmt = stmt.where(EvidenceRecord.processing_status == processing_status)
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(
            or_(
                EvidenceRecord.original_source_record_id.ilike(pattern),
                EvidenceRecord.original_file_reference.ilike(pattern),
                EvidenceRecord.source_application.ilike(pattern),
                cast(EvidenceRecord.raw_metadata_json, String).ilike(pattern),
            )
        )
    stmt = stmt.order_by(EvidenceRecord.normalized_timestamp_utc.asc()).offset(offset).limit(limit)
    return list(db.scalars(stmt).all())


@router.get("/evidence/{evidence_id}", response_model=EvidenceRecordResponse)
def get_evidence_record(
    evidence_id: uuid.UUID, db: Session = Depends(get_db)
) -> EvidenceRecord:
    """Retrieve a single evidence record with full original source reference."""
    rec = db.get(EvidenceRecord, evidence_id)
    if not rec:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evidence record not found")
    return rec


@router.get("/conversations", response_model=list[ConversationResponse])
def list_conversations(
    case_id: uuid.UUID = Query(...),
    q: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
) -> list[Conversation]:
    """List reconstructed conversations for a case."""
    stmt = select(Conversation).where(Conversation.case_id == case_id)
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(
            or_(
                Conversation.title.ilike(pattern),
                Conversation.source_conversation_id.ilike(pattern),
                cast(Conversation.participants_json, String).ilike(pattern),
            )
        )
    return list(db.scalars(stmt.order_by(Conversation.started_at_utc.asc())).all())


@router.get("/conversations/{conversation_id}", response_model=ConversationDetailResponse)
def get_conversation_detail(
    conversation_id: uuid.UUID, db: Session = Depends(get_db)
) -> Conversation:
    """Get a reconstructed conversation with all messages in chronological order."""
    conv = db.scalar(
        select(Conversation)
        .options(selectinload(Conversation.messages))
        .where(Conversation.id == conversation_id)
    )
    if not conv:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    return conv


@router.get("/contacts", response_model=list[ContactResponse])
def list_contacts(
    case_id: uuid.UUID = Query(...),
    q: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
) -> list[Contact]:
    """List contacts for a case."""
    stmt = (
        select(Contact)
        .options(selectinload(Contact.phone_numbers))
        .where(Contact.case_id == case_id)
    )
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(Contact.display_name.ilike(pattern))
    return list(db.scalars(stmt).all())


@router.get("/calls", response_model=list[CallLogResponse])
def list_calls(
    case_id: uuid.UUID = Query(...),
    q: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
) -> list[CallLog]:
    """List call logs for a case."""
    stmt = select(CallLog).where(CallLog.case_id == case_id)
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(or_(CallLog.caller.ilike(pattern), CallLog.callee.ilike(pattern)))
    return list(db.scalars(stmt.order_by(CallLog.call_time_utc.asc())).all())


@router.get("/media", response_model=list[MediaAssetResponse])
def list_media(
    case_id: uuid.UUID = Query(...),
    media_type: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
) -> list[MediaAsset]:
    """List image, audio, and video assets for a case."""
    stmt = select(MediaAsset).where(MediaAsset.case_id == case_id)
    if media_type:
        stmt = stmt.where(MediaAsset.media_type == media_type)
    return list(db.scalars(stmt.order_by(MediaAsset.recorded_at_utc.asc())).all())


@router.get("/documents", response_model=list[DocumentResponse])
def list_documents(
    case_id: uuid.UUID = Query(...),
    q: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
) -> list[Document]:
    """List documents for a case."""
    stmt = select(Document).where(Document.case_id == case_id)
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(
            or_(Document.title.ilike(pattern), Document.file_reference.ilike(pattern))
        )
    return list(db.scalars(stmt).all())
