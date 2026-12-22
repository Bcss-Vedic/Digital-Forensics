"""Phase 9 tests: Structured Investigation Report generation."""

from pathlib import Path

from fastapi.testclient import TestClient

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "synthetic_xamn_export.json"


def test_generate_report_includes_decisions_and_limitations(api_client: TestClient) -> None:
    case_id = api_client.post(
        "/api/v1/cases",
        json={"case_number": "CASE-2026-900", "title": "Reporting Test"},
    ).json()["id"]
    ext_id = api_client.post(
        f"/api/v1/cases/{case_id}/extractions",
        data={"extraction_name": "Rep_Fixture"},
        files={"files": ("synthetic_xamn_export.json", FIXTURE_PATH.read_bytes(), "application/json")},
    ).json()["extraction"]["id"]
    api_client.post(f"/api/v1/extractions/{ext_id}/process")

    ask_resp = api_client.post(
        "/api/v1/investigations/ask",
        json={"case_id": case_id, "question": "Summarize threads."},
    )
    finding_id = ask_resp.json()["findings"][0]["id"]
    api_client.post(
        f"/api/v1/findings/{finding_id}/review",
        json={"decision": "accepted", "examiner_notes": "Confirmed."},
    )

    rep_resp = api_client.post(
        "/api/v1/reports/generate",
        json={"case_id": case_id, "include_pending": True, "output_format": "markdown"},
    )
    assert rep_resp.status_code == 200
    data = rep_resp.json()
    assert data["findings_count"] == 2
    assert Path(data["markdown_path"]).exists()
    assert "Examiner Decision**: `accepted`" in data["markdown_content"]
    assert "Alternative Explanations" in data["markdown_content"]
