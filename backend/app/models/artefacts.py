"""Normalized forensic artefact models: conversations, messages, contacts, calls, media, documents."""

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.database.types import PortableJSON, PortableUUID


class Conversation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Reconstructed messaging conversation thread."""

    __tablename__ = "conversations"

    case_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    extraction_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID, ForeignKey("extractions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_conversation_id: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    source_application: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    title: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    participants_json: Mapped[list] = mapped_column(PortableJSON, default=list, nullable=False)
    message_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    started_at_utc: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at_utc: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    messages: Mapped[list["Message"]] = relationship(
        "Message", back_populates="conversation", order_by="Message.sent_at_utc"
    )


class Message(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Individual SMS, WhatsApp, or messaging record linked to an EvidenceRecord."""

    __tablename__ = "messages"

    case_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    extraction_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID, ForeignKey("extractions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID, ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    evidence_record_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID, ForeignKey("evidence_records.id", ondelete="CASCADE"), nullable=False, index=True
    )
    original_source_record_id: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    source_application: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    sender: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, index=True)
    recipient: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, index=True)
    body: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    language: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    sent_at_raw: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    sent_at_utc: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    attachments_json: Mapped[list] = mapped_column(PortableJSON, default=list, nullable=False)

    conversation: Mapped["Conversation"] = relationship("Conversation", back_populates="messages")


class Contact(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Normalized contact entry (saved name is not treated as verified identity)."""

    __tablename__ = "contacts"

    case_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    extraction_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID, ForeignKey("extractions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    evidence_record_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID, ForeignKey("evidence_records.id", ondelete="CASCADE"), nullable=False, index=True
    )
    original_source_record_id: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, index=True)
    emails_json: Mapped[list] = mapped_column(PortableJSON, default=list, nullable=False)
    accounts_json: Mapped[list] = mapped_column(PortableJSON, default=list, nullable=False)

    phone_numbers: Mapped[list["PhoneNumber"]] = relationship("PhoneNumber", back_populates="contact")


class PhoneNumber(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Normalized phone number linked to a case/contact."""

    __tablename__ = "phone_numbers"

    case_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    contact_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        PortableUUID, ForeignKey("contacts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    raw_number: Mapped[str] = mapped_column(String(64), nullable=False)
    normalized_number: Mapped[str] = mapped_column(String(64), nullable=False, index=True)

    contact: Mapped[Optional["Contact"]] = relationship("Contact", back_populates="phone_numbers")


class CallLog(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Call log record preserving incoming/outgoing/missed direction and duration."""

    __tablename__ = "call_logs"

    case_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    extraction_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID, ForeignKey("extractions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    evidence_record_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID, ForeignKey("evidence_records.id", ondelete="CASCADE"), nullable=False, index=True
    )
    original_source_record_id: Mapped[str] = mapped_column(String(255), nullable=False)
    direction: Mapped[str] = mapped_column(String(32), default="unknown", nullable=False, index=True)
    caller: Mapped[Optional[str]] = mapped_column(String(128), nullable=True, index=True)
    callee: Mapped[Optional[str]] = mapped_column(String(128), nullable=True, index=True)
    duration_seconds: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    call_time_raw: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    call_time_utc: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)


class MediaAsset(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Image, audio, or video asset metadata and AI processing outputs."""

    __tablename__ = "media_assets"

    case_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    extraction_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID, ForeignKey("extractions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    evidence_record_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID, ForeignKey("evidence_records.id", ondelete="CASCADE"), nullable=False, index=True
    )
    evidence_file_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        PortableUUID, ForeignKey("evidence_files.id", ondelete="SET NULL"), nullable=True
    )
    original_source_record_id: Mapped[str] = mapped_column(String(255), nullable=False)
    media_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)  # image | audio | video
    file_reference: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    sha256_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    ocr_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    visual_observations: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict] = mapped_column(PortableJSON, default=dict, nullable=False)
    recorded_at_utc: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)


class AudioTranscript(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Timestamped speech-to-text transcript segment for audio or video audio tracks."""

    __tablename__ = "audio_transcripts"

    case_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    media_asset_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID, ForeignKey("media_assets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    language: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    full_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    segments_json: Mapped[list] = mapped_column(PortableJSON, default=list, nullable=False)
    confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    model_name: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)


class VideoFrame(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Extracted video frame with timestamp and visual/OCR observation."""

    __tablename__ = "video_frames"

    case_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    media_asset_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID, ForeignKey("media_assets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    frame_index: Mapped[int] = mapped_column(Integer, nullable=False)
    timestamp_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    frame_path: Mapped[str] = mapped_column(Text, nullable=False)
    ocr_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    observation: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class Document(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Normalized document (PDF, DOCX, XLSX, TXT) linked to an EvidenceRecord."""

    __tablename__ = "documents"

    case_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    extraction_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID, ForeignKey("extractions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    evidence_record_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID, ForeignKey("evidence_records.id", ondelete="CASCADE"), nullable=False, index=True
    )
    original_source_record_id: Mapped[str] = mapped_column(String(255), nullable=False)
    file_reference: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    document_type: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    title: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    page_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    metadata_json: Mapped[dict] = mapped_column(PortableJSON, default=dict, nullable=False)

    pages: Mapped[list["DocumentPage"]] = relationship(
        "DocumentPage", back_populates="document", order_by="DocumentPage.page_number"
    )


class DocumentPage(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Page or spreadsheet sheet text extracted from a Document."""

    __tablename__ = "document_pages"

    case_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    sheet_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    extracted_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    ocr_used: Mapped[bool] = mapped_column(default=False, nullable=False)

    document: Mapped["Document"] = relationship("Document", back_populates="pages")
