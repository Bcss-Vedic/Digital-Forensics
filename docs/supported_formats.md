# Supported Forensic Export Formats

> **Important**: Proprietary binary `.xry` files are **not** directly parsed without inspecting a real sanitized sample export. Do not invent a proprietary XRY parser.

## Currently Supported Formats

| Format ID | Adapter | Version | Status | Notes |
| --- | --- | --- | --- | --- |
| `xamn_extended_xml` | `XamnExtendedXmlAdapter` | `5.0.0-xamn-xml` | Active | Streaming XML parser (`iterparse`) for XAMN ExtendedXML v5.0 exports (`<xryfile schemaversion="5.0">`) with media subfolder linking. |
| `synthetic_xamn_json` | `SyntheticXamnJsonAdapter` | `1.0.0-synthetic` | Active (Test Fixture) | Clearly labeled synthetic XAMN-compatible JSON export (`export_schema: "synthetic_xamn_v1"`) used to validate ingestion, hashing, inventory, and unsupported-record preservation. |

## Pending Real-World Adapters
- **XAMN XML / JSON Report Export**: Pending inspection of a real sanitized XAMN export.
- **Magnet AXIOM Export**: Pending inspection of a real sanitized AXIOM export.

## Unsupported Artefact Policy
Unrecognized or unsupported artefact types are **never silently discarded**. They are persisted in `evidence_records` with `processing_status = "unsupported"`, retaining their `original_source_record_id` and `raw_metadata_json`, and surfaced in the Extraction Inventory API.
