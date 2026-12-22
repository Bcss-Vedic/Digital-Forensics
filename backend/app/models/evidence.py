"""EvidenceFile and EvidenceRecord ORM models with strict forensic provenance."""

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.database.types import PortableJSON, PortableUUID


class EvidenceFile(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Immutable reference to an original or derivative file on local storage."""

    __tablename__ = "evidence_files"

    case_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID,
        ForeignKey("cases.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    extraction_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID,
        ForeignKey("extractions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    original_filename: Mapped[str] = mapped_column(String(512), nullable=False)
    relative_source_path: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    stored_path: Mapped[str] = mapped_column(Text, nullable=False)
    storage_tier: Mapped[str] = mapped_column(
        String(32), default="original", nullable=False, index=True
    )
    mime_type: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    file_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    is_corrupt: Mapped[bool] = mapped_column(default=False, nullable=False)


class EvidenceRecord(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Normalized evidence record preserving original forensic identifiers and timestamps."""

    __tablename__ = "evidence_records"
    __table_args__ = (
        Index("ix_evidence_records_case_type", "case_id", "evidence_type"),
        Index(
            "ix_evidence_records_extraction_source_id",
            "extraction_id",
            "original_source_record_id",
        ),
    )

    case_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID,
        ForeignKey("cases.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    extraction_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID,
        ForeignKey("extractions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    device_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        PortableUUID,
        ForeignKey("devices.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    evidence_file_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        PortableUUID,
        ForeignKey("evidence_files.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    # Mandatory forensic provenance fields
    source_application: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    original_source_record_id: Mapped[str] = mapped_column(String(255), nullable=False)
    original_file_reference: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    evidence_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)

    # Timestamps: keep original raw timestamp separate from normalized UTC timestamp
    original_timestamp_raw: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    normalized_timestamp_utc: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    source_timezone: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

    attachment_references_json: Mapped[list] = mapped_column(PortableJSON, default=list, nullable=False)
    sha256_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    parser_version: Mapped[str] = mapped_column(String(64), nullable=False)

    processing_status: Mapped[str] = mapped_column(
        String(32), default="pending", nullable=False, index=True
    )
    processing_history_json: Mapped[list] = mapped_column(PortableJSON, default=list, nullable=False)
    raw_metadata_json: Mapped[dict] = mapped_column(PortableJSON, default=dict, nullable=False)
