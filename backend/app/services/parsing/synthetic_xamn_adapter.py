"""Synthetic XAMN-style JSON export adapter for development and validation.

NOTE: This adapter is explicitly for the synthetic XAMN-compatible JSON test fixture
and does NOT claim compatibility with proprietary binary .xry files. Real XAMN/XRY
adapters must be added after inspecting a real sanitized export.
"""

import json
from pathlib import Path
from typing import Any

from app.services.parsing.base import (
    ExportParserAdapter,
    ParsedDeviceInfo,
    ParsedEvidenceRecord,
    ParsedExportResult,
    normalize_iso_timestamp,
)

SUPPORTED_ARTEFACT_TYPES = {
    "message",
    "sms",
    "whatsapp_message",
    "contact",
    "call_log",
    "image",
    "audio",
    "video",
    "document",
    "location",
}


class SyntheticXamnJsonAdapter(ExportParserAdapter):
    """Parser adapter for clearly labeled synthetic XAMN-compatible JSON exports."""

    adapter_name = "synthetic_xamn_json_adapter"
    parser_version = "1.0.0-synthetic"
    source_format = "synthetic_xamn_json"

    def _find_manifest_json(self, root_path: Path) -> Path | None:
        if root_path.is_file() and root_path.suffix.lower() == ".json":
            return root_path
        if root_path.is_dir():
            for candidate in sorted(root_path.rglob("*.json")):
                return candidate
        return None

    def can_parse(self, root_path: Path) -> bool:
        json_file = self._find_manifest_json(root_path)
        if not json_file:
            return False
        try:
            data = json.loads(json_file.read_text(encoding="utf-8"))
        except Exception:
            return False
        return isinstance(data, dict) and data.get("export_schema") == "synthetic_xamn_v1"

    def parse(self, root_path: Path) -> ParsedExportResult:
        json_file = self._find_manifest_json(root_path)
        if not json_file:
            raise FileNotFoundError(f"No JSON export found at {root_path}")

        data: dict[str, Any] = json.loads(json_file.read_text(encoding="utf-8"))

        device_raw = data.get("device") or {}
        device = None
        if device_raw:
            device = ParsedDeviceInfo(
                device_label=str(device_raw.get("label") or "Extracted Device"),
                manufacturer=device_raw.get("manufacturer"),
                model=device_raw.get("model"),
                os_name=device_raw.get("os_name"),
                os_version=device_raw.get("os_version"),
                imei=device_raw.get("imei"),
                serial_number=device_raw.get("serial_number"),
                metadata=device_raw,
            )

        records: list[ParsedEvidenceRecord] = []
        warnings: list[str] = []

        for idx, item in enumerate(data.get("artefacts", [])):
            if not isinstance(item, dict):
                records.append(
                    ParsedEvidenceRecord(
                        original_source_record_id=f"malformed_{idx}",
                        evidence_type="unknown",
                        processing_status="failed",
                        error_detail="Artefact entry is not a JSON object",
                        raw_metadata={"raw_value": str(item)},
                    )
                )
                continue

            source_id = str(item.get("record_id") or f"missing_id_{idx}")
            artefact_type = str(item.get("type") or "unknown").lower()
            raw_ts = item.get("timestamp")
            norm_ts = normalize_iso_timestamp(raw_ts)

            if item.get("corrupt") is True:
                status = "failed"
                error_detail = str(item.get("error") or "Marked corrupt in export")
            elif artefact_type not in SUPPORTED_ARTEFACT_TYPES:
                status = "unsupported"
                error_detail = f"Unsupported artefact type: {artefact_type}"
                warnings.append(f"Preserved unsupported artefact {source_id} ({artefact_type})")
            else:
                status = "pending"
                error_detail = None

            attachments = item.get("attachments") or []
            if not isinstance(attachments, list):
                attachments = [str(attachments)]

            records.append(
                ParsedEvidenceRecord(
                    original_source_record_id=source_id,
                    evidence_type=artefact_type,
                    source_application=item.get("application"),
                    original_file_reference=item.get("file_reference") or json_file.name,
                    original_timestamp_raw=raw_ts,
                    normalized_timestamp_utc=norm_ts,
                    source_timezone=item.get("timezone"),
                    attachment_references=[str(a) for a in attachments],
                    sha256_hash=item.get("sha256"),
                    processing_status=status,
                    error_detail=error_detail,
                    raw_metadata=item,
                )
            )

        return ParsedExportResult(
            source_format=self.source_format,
            adapter_name=self.adapter_name,
            parser_version=self.parser_version,
            device=device,
            records=records,
            warnings=warnings,
        )
