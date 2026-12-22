"""Phase 10 tests: Authentication, RBAC, ZipSlip rejection, case isolation, and immutability."""

import io
import stat
import uuid
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.security import decode_access_token, hash_password, verify_password
from app.services.ingestion.storage_service import ImmutableStorageService

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "synthetic_xamn_export.json"


def test_password_hashing_and_auth_endpoints(api_client: TestClient) -> None:
    hashed = hash_password("ForensicPass#2026")
    assert verify_password("ForensicPass#2026", hashed) is True
    assert verify_password("wrong", hashed) is False

    reg = api_client.post(
        "/api/v1/auth/register",
        json={
            "username": "examiner1",
            "email": "examiner1@forensics.local",
            "full_name": "Lead Examiner",
            "password": "StrongPassword123!",
            "role_name": "lead_examiner",
        },
    )
    assert reg.status_code == 201

    login = api_client.post(
        "/api/v1/auth/login",
        json={"username": "examiner1", "password": "StrongPassword123!"},
    )
    assert login.status_code == 200
    token = login.json()["access_token"]
    payload = decode_access_token(token)
    assert payload["role"] == "lead_examiner"

    me = api_client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["username"] == "examiner1"

    unauth = api_client.get("/api/v1/auth/me")
    assert unauth.status_code == 401


def test_zipslip_path_traversal_rejected(db_session, tmp_path: Path) -> None:
    bad_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("../../outside.txt", "malicious")

    storage = ImmutableStorageService()
    with pytest.raises(ValueError, match="Unsafe archive member path rejected"):
        storage.extract_archive_to_derivatives(bad_zip, uuid.uuid4(), uuid.uuid4())


def test_original_file_stored_read_only(db_session) -> None:
    storage = ImmutableStorageService()
    res = storage.store_original_stream(
        uuid.uuid4(),
        uuid.uuid4(),
        "evidence.bin",
        io.BytesIO(b"IMMUTABLE_EVIDENCE"),
    )
    mode = stat.S_IMODE(res.stored_path.stat().st_mode)
    assert mode == 0o444


def test_case_isolation_prevents_cross_case_leakage(api_client: TestClient) -> None:
    case_a = api_client.post(
        "/api/v1/cases", json={"case_number": "ISO-A", "title": "Case A"}
    ).json()["id"]
    case_b = api_client.post(
        "/api/v1/cases", json={"case_number": "ISO-B", "title": "Case B"}
    ).json()["id"]

    ext_a = api_client.post(
        f"/api/v1/cases/{case_a}/extractions",
        data={"extraction_name": "ExtA"},
        files={"files": ("synthetic_xamn_export.json", FIXTURE_PATH.read_bytes(), "application/json")},
    ).json()["extraction"]["id"]
    api_client.post(f"/api/v1/extractions/{ext_a}/process")

    # Case B must see 0 evidence records, 0 conversations, 0 findings
    assert api_client.get(f"/api/v1/evidence?case_id={case_b}").json() == []
    assert api_client.get(f"/api/v1/conversations?case_id={case_b}").json() == []
    assert api_client.get(f"/api/v1/findings?case_id={case_b}").json() == []
