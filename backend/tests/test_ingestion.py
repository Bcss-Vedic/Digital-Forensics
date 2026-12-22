"""Phase 2 tests: cases, extraction upload, SHA-256 integrity, synthetic XAMN parser, and inventory."""

import hashlib
import json
from pathlib import Path

from fastapi.testclient import TestClient

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "synthetic_xamn_export.json"


def test_case_and_synthetic_xamn_ingestion_flow(api_client: TestClient) -> None:
    # 1. Create a case
    case_resp = api_client.post(
        "/api/v1/cases",
        json={
            "case_number": "CASE-2026-100",
            "title": "Synthetic XAMN Pilot Investigation",
            "description": "Authorized test fixture validation",
        },
    )
    assert case_resp.status_code == 201
    case_id = case_resp.json()["id"]

    # 2. Upload synthetic XAMN export
    raw_bytes = FIXTURE_PATH.read_bytes()
    expected_sha256 = hashlib.sha256(raw_bytes).hexdigest()

    upload_resp = api_client.post(
        f"/api/v1/cases/{case_id}/extractions",
        data={"extraction_name": "Pixel8_Synthetic_Export"},
        files={"files": ("synthetic_xamn_export.json", raw_bytes, "application/json")},
    )
    assert upload_resp.status_code == 201
    extraction_id = upload_resp.json()["extraction"]["id"]
    manifest_path = Path(upload_resp.json()["extraction"]["manifest_path"])
    assert manifest_path.exists()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["files"][0]["sha256_hash"] == expected_sha256

    # 3. Process extraction (parse + normalize)
    proc_resp = api_client.post(f"/api/v1/extractions/{extraction_id}/process")
    assert proc_resp.status_code == 200
    job = proc_resp.json()
    assert job["status"] == "completed"
    assert job["total_items"] == 8
    assert job["failed_items"] == 0

    # 4. Idempotent re-processing should not duplicate records
    reproc_resp = api_client.post(f"/api/v1/extractions/{extraction_id}/process")
    assert reproc_resp.status_code == 200

    # 5. Check inventory (including unsupported artefact preservation)
    inv_resp = api_client.get(f"/api/v1/extractions/{extraction_id}/inventory")
    assert inv_resp.status_code == 200
    inv = inv_resp.json()
    assert inv["source_format"] == "synthetic_xamn_json"
    assert inv["parser_adapter"] == "synthetic_xamn_json_adapter"
    assert inv["total_files"] == 1
    assert inv["total_records"] == 8
    assert inv["status_counts"]["processed"] == 7
    assert inv["status_counts"]["unsupported"] == 1
    assert inv["unsupported_records"][0]["original_source_record_id"] == "XAMN-UNSUP-0008"


def test_unrecognized_export_is_preserved_without_data_loss(api_client: TestClient) -> None:
    case_resp = api_client.post(
        "/api/v1/cases",
        json={"case_number": "CASE-2026-101", "title": "Unsupported Format Case"},
    )
    case_id = case_resp.json()["id"]

    upload_resp = api_client.post(
        f"/api/v1/cases/{case_id}/extractions",
        data={"extraction_name": "Unknown_Binary_Export"},
        files={"files": ("unknown.xry", b"BINARY_XRY_PLACEHOLDER", "application/octet-stream")},
    )
    assert upload_resp.status_code == 201
    extraction_id = upload_resp.json()["extraction"]["id"]

    proc_resp = api_client.post(f"/api/v1/extractions/{extraction_id}/process")
    assert proc_resp.status_code == 200
    assert proc_resp.json()["status"] == "completed_with_warnings"

    inv_resp = api_client.get(f"/api/v1/extractions/{extraction_id}/inventory")
    assert inv_resp.status_code == 200
    assert inv_resp.json()["status"] == "unsupported_format"
    assert inv_resp.json()["total_files"] == 1
