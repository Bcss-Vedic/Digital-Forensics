"""Knowledge graph entities, timeline events, and provenance-backed relationships."""

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.database.types import PortableJSON, PortableUUID


class Entity(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Source-backed entity extracted from case evidence."""

    __tablename__ = "entities"

    case_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    entity_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    canonical_value: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    display_label: Mapped[str] = mapped_column(String(255), nullable=False)
    source_evidence_ids_json: Mapped[list] = mapped_column(PortableJSON, default=list, nullable=False)
    confidence: Mapped[str] = mapped_column(String(32), default="moderate", nullable=False)


class Event(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Chronological event preserving exact timestamp semantics (never conflating timestamp types)."""

    __tablename__ = "events"

    case_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    timestamp_type: Mapped[str] = mapped_column(
        String(64), nullable=False, index=True
    )  # message_sent_time | call_time | file_creation_time | media_recording_time | described_event_time | extraction_time
    timestamp_raw: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    timestamp_utc: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    description: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_record_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID, ForeignKey("evidence_records.id", ondelete="CASCADE"), nullable=False, index=True
    )
    original_source_record_id: Mapped[str] = mapped_column(String(255), nullable=False)


class EntityRelationship(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Provenance-backed relationship between two evidence/entity nodes."""

    __tablename__ = "entity_relationships"

    case_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_node: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    target_node: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    relationship_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    supporting_evidence_ids_json: Mapped[list] = mapped_column(PortableJSON, default=list, nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    method_used: Mapped[str] = mapped_column(String(128), nullable=False)
    confidence: Mapped[str] = mapped_column(String(32), default="moderate", nullable=False)
    is_explicit: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    review_status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False)
