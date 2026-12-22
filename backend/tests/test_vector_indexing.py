"""Tests for CaseIndexingService (Qdrant indexing of messages, OCR, transcripts, frames, docs)."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.models.artefacts import AudioTranscript, Document, DocumentPage, MediaAsset, VideoFrame
from app.models.case import Case, Extraction
from app.models.evidence import EvidenceRecord
from app.services.connections import ServiceStatus
from app.services.search.indexing_service import CaseIndexingService

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "synthetic_xamn_export.json"


def test_case_indexing_service_collects_all_content_types(db_session) -> None:
    case = Case(case_number="CASE-VEC-1", title="Vector Indexing Test")
    db_session.add(case)
    db_session.flush()
    ext = Extraction(case_id=case.id, extraction_name="VecExt")
    db_session.add(ext)
    db_session.flush()
    rec = EvidenceRecord(
        case_id=case.id,
        extraction_id=ext.id,
        original_source_record_id="REC-1",
        evidence_type="image",
        parser_version="1.0",
    )
    db_session.add(rec)
    db_session.flush()

    asset = MediaAsset(
        case_id=case.id,
        extraction_id=ext.id,
        evidence_record_id=rec.id,
        original_source_record_id="REC-1",
        media_type="image",
        ocr_text="100g green packet",
        visual_observations="Digital scale on table",
    )
    db_session.add(asset)
    db_session.flush()

    db_session.add(
        AudioTranscript(case_id=case.id, media_asset_id=asset.id, full_text="Bring the parcel at 5 PM")
    )
    db_session.add(
        VideoFrame(
            case_id=case.id,
            media_asset_id=asset.id,
            frame_index=0,
            timestamp_seconds=0.0,
            frame_path="f.jpg",
            observation="White powder bag",
        )
    )
    doc = Document(
        case_id=case.id,
        extraction_id=ext.id,
        evidence_record_id=rec.id,
        original_source_record_id="DOC-1",
        document_type="pdf",
        title="ledger.pdf",
    )
    db_session.add(doc)
    db_session.flush()
    db_session.add(
        DocumentPage(case_id=case.id, document_id=doc.id, page_number=1, extracted_text="Total due: 50000")
    )
    db_session.flush()

    mock_qdrant = MagicMock()
    mock_qdrant.get_collections.return_value = SimpleNamespace(collections=[])

    with (
        patch(
            "app.services.search.indexing_service.check_qdrant_connection",
            return_value=ServiceStatus(name="qdrant", healthy=True, detail="readyz OK"),
        ),
        patch("app.services.search.vector_store.get_qdrant_client", return_value=mock_qdrant),
    ):
        res = CaseIndexingService().index_case(db_session, case.id)

    assert res["indexed"] == 4  # media_asset, transcript, video_frame, document_page
    assert mock_qdrant.upsert.called
    points = mock_qdrant.upsert.call_args.kwargs["points"]
    assert all(p.payload["case_id"] == str(case.id) for p in points)


def test_index_vectors_endpoint(api_client: TestClient) -> None:
    case_id = api_client.post(
        "/api/v1/cases", json={"case_number": "CASE-VEC-2", "title": "API Vector Test"}
    ).json()["id"]
    ext_id = api_client.post(
        f"/api/v1/cases/{case_id}/extractions",
        data={"extraction_name": "VecFix"},
        files={"files": ("synthetic_xamn_export.json", FIXTURE_PATH.read_bytes(), "application/json")},
    ).json()["extraction"]["id"]
    api_client.post(f"/api/v1/extractions/{ext_id}/process")

    mock_qdrant = MagicMock()
    mock_qdrant.get_collections.return_value = SimpleNamespace(collections=[])
    with (
        patch(
            "app.services.search.indexing_service.check_qdrant_connection",
            return_value=ServiceStatus(name="qdrant", healthy=True, detail="readyz OK"),
        ),
        patch("app.services.search.vector_store.get_qdrant_client", return_value=mock_qdrant),
    ):
        resp = api_client.post(f"/api/v1/cases/{case_id}/index-vectors")

    assert resp.status_code == 200
    assert resp.json()["indexed"] == 3  # 3 messages in synthetic fixture
