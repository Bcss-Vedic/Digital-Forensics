"""Phase 6 tests: Image/OCR, Audio, Video, Document, and Contact/Call agents."""

import uuid
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.agents.contact_call_agent.agent import ContactCallAgent
from app.agents.document_agent.agent import DocumentAgent
from app.agents.image_agent.agent import ImageOCRAgent
from app.models.artefacts import Document, MediaAsset
from app.models.case import Case, Extraction
from app.models.evidence import EvidenceRecord
from app.services.ai.llm_gateway import LLMResponse
from app.services.connections import ServiceStatus

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "synthetic_xamn_export.json"


def test_multimodal_pipeline_endpoint(api_client: TestClient) -> None:
    case_id = api_client.post(
        "/api/v1/cases",
        json={"case_number": "CASE-2026-600", "title": "Multimodal Test"},
    ).json()["id"]
    ext_id = api_client.post(
        f"/api/v1/cases/{case_id}/extractions",
        data={"extraction_name": "MM_Fixture"},
        files={"files": ("synthetic_xamn_export.json", FIXTURE_PATH.read_bytes(), "application/json")},
    ).json()["extraction"]["id"]
    api_client.post(f"/api/v1/extractions/{ext_id}/process")

    resp = api_client.post(f"/api/v1/cases/{case_id}/analyze-multimodal")
    assert resp.status_code == 200
    data = resp.json()
    assert data["images_analyzed"] == 1
    assert data["documents_analyzed"] == 1
    assert "Analyzed 1 contact(s) and 1 call log(s)" in data["contact_call_summary"]


def test_document_agent_extracts_txt_file(db_session, tmp_path: Path) -> None:
    case = Case(case_number="CASE-2026-601", title="Doc Test")
    db_session.add(case)
    db_session.flush()
    ext = Extraction(case_id=case.id, extraction_name="DocExt")
    db_session.add(ext)
    db_session.flush()
    rec = EvidenceRecord(
        case_id=case.id,
        extraction_id=ext.id,
        original_source_record_id="DOC-TXT-1",
        evidence_type="document",
        parser_version="1.0",
    )
    db_session.add(rec)
    db_session.flush()

    txt_file = tmp_path / "notes.txt"
    txt_file.write_text("Invoice #442: Sector 18 warehouse delivery.", encoding="utf-8")

    doc = Document(
        case_id=case.id,
        extraction_id=ext.id,
        evidence_record_id=rec.id,
        original_source_record_id="DOC-TXT-1",
        file_reference="notes.txt",
        document_type="txt",
        title="notes.txt",
    )
    db_session.add(doc)
    db_session.flush()

    out = DocumentAgent().process_document(db_session, doc, txt_file)
    assert doc.page_count == 1
    assert out.confidence == "high"
    assert len(doc.pages) == 1
    assert "Invoice #442" in (doc.pages[0].extracted_text or "")


def test_contact_call_agent_does_not_conflate_name_with_identity(db_session) -> None:
    case = Case(case_number="CASE-2026-602", title="Contact Limitation Test")
    db_session.add(case)
    db_session.flush()
    out = ContactCallAgent().analyze_case(db_session, case.id)
    assert any("not be treated as a verified legal identity" in lim for lim in out.limitations)


def test_image_agent_calls_vlm_when_ollama_healthy(db_session, tmp_path: Path) -> None:
    case = Case(case_number="CASE-2026-603", title="VLM Image Test")
    db_session.add(case)
    db_session.flush()
    ext = Extraction(case_id=case.id, extraction_name="VLMExt")
    db_session.add(ext)
    db_session.flush()
    rec = EvidenceRecord(
        case_id=case.id,
        extraction_id=ext.id,
        original_source_record_id="IMG-VLM-1",
        evidence_type="image",
        parser_version="1.0",
    )
    db_session.add(rec)
    db_session.flush()

    img_file = tmp_path / "sample.jpg"
    img_file.write_bytes(b"FAKEJPEGDATA")
    asset = MediaAsset(
        case_id=case.id,
        extraction_id=ext.id,
        evidence_record_id=rec.id,
        original_source_record_id="IMG-VLM-1",
        media_type="image",
        file_reference="sample.jpg",
    )
    db_session.add(asset)
    db_session.flush()

    mock_vlm = LLMResponse(
        text="Visible digital scale and small zip-lock pouches on a table.",
        model_name="qwen2.5vl:7b",
        provider="ollama",
        latency_ms=42.0,
        raw={},
    )
    with (
        patch(
            "app.agents.image_agent.agent.check_ollama_connection",
            return_value=ServiceStatus(name="ollama", healthy=True, detail="ok"),
        ),
        patch("app.agents.image_agent.agent.LocalLLMGateway.generate", return_value=mock_vlm) as m_gen,
    ):
        out = ImageOCRAgent().process_asset(db_session, asset, img_file)

    assert m_gen.called
    assert len(m_gen.call_args.kwargs["images"]) == 1
    assert "digital scale" in (asset.visual_observations or "")
    assert "digital scale" in out.observation
