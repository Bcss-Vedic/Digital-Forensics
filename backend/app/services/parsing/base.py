"""Base interfaces for version-aware forensic export parser adapters."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional


@dataclass
class ParsedDeviceInfo:
    """Normalized device metadata extracted from an export."""

    device_label: str
    manufacturer: Optional[str] = None
    model: Optional[str] = None
    os_name: Optional[str] = None
    os_version: Optional[str] = None
    imei: Optional[str] = None
    serial_number: Optional[str] = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ParsedEvidenceRecord:
    """Normalized evidence record produced by a parser adapter."""

    original_source_record_id: str
    evidence_type: str
    source_application: Optional[str] = None
    original_file_reference: Optional[str] = None
    original_timestamp_raw: Optional[str] = None
    normalized_timestamp_utc: Optional[datetime] = None
    source_timezone: Optional[str] = None
    attachment_references: list[str] = field(default_factory=list)
    sha256_hash: Optional[str] = None
    processing_status: str = "pending"  # pending | processed | unsupported | failed
    error_detail: Optional[str] = None
    raw_metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ParsedExportResult:
    """Complete output of a parser adapter run."""

    source_format: str
    adapter_name: str
    parser_version: str
    device: Optional[ParsedDeviceInfo] = None
    records: list[ParsedEvidenceRecord] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def normalize_iso_timestamp(raw_ts: Optional[str]) -> Optional[datetime]:
    """Parse an ISO-8601 timestamp string into a UTC-aware datetime if valid."""
    if not raw_ts or not isinstance(raw_ts, str):
        return None
    cleaned = raw_ts.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


class ExportParserAdapter(ABC):
    """Abstract base class for version-aware forensic export adapters."""

    adapter_name: str
    parser_version: str
    source_format: str

    @abstractmethod
    def can_parse(self, root_path: Path) -> bool:
        """Return True if this adapter recognizes the export structure."""

    @abstractmethod
    def parse(self, root_path: Path) -> ParsedExportResult:
        """Parse the export at root_path into normalized records without modifying originals."""
