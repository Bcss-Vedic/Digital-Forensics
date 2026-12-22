"""Case, Device, and Extraction ORM models."""

import uuid
from typing import Optional

from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.database.types import PortableJSON, PortableUUID


class Case(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Forensic investigation case."""

    __tablename__ = "cases"

    case_number: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="open", nullable=False, index=True)
    lead_examiner_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        PortableUUID,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    metadata_json: Mapped[dict] = mapped_column(PortableJSON, default=dict, nullable=False)

    extractions: Mapped[list["Extraction"]] = relationship(
        "Extraction", back_populates="case", cascade="all, delete-orphan"
    )
    devices: Mapped[list["Device"]] = relationship(
        "Device", back_populates="case", cascade="all, delete-orphan"
    )


class Device(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Mobile or digital device associated with a case/extraction."""

    __tablename__ = "devices"

    case_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID,
        ForeignKey("cases.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    device_label: Mapped[str] = mapped_column(String(255), nullable=False)
    manufacturer: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    model: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    os_name: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    os_version: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    imei: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    serial_number: Mapped[Optional[str]] = mapped_column(String(128), nullable=True, index=True)
    metadata_json: Mapped[dict] = mapped_column(PortableJSON, default=dict, nullable=False)

    case: Mapped["Case"] = relationship("Case", back_populates="devices")
    extractions: Mapped[list["Extraction"]] = relationship("Extraction", back_populates="device")


class Extraction(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Authorized forensic extraction (e.g., XRY/XAMN export) linked to a case."""

    __tablename__ = "extractions"

    case_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID,
        ForeignKey("cases.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    device_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        PortableUUID,
        ForeignKey("devices.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    extraction_name: Mapped[str] = mapped_column(String(255), nullable=False)
    source_format: Mapped[str] = mapped_column(String(64), nullable=False, default="unknown")
    parser_adapter: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    parser_version: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False, index=True)
    manifest_path: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    summary_stats_json: Mapped[dict] = mapped_column(PortableJSON, default=dict, nullable=False)

    case: Mapped["Case"] = relationship("Case", back_populates="extractions")
    device: Mapped[Optional["Device"]] = relationship("Device", back_populates="extractions")
