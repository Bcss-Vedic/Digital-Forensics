"""Phase 7 tests: Entity/Event extraction, Correlation, Knowledge Graph, and Timeline."""

from pathlib import Path

from fastapi.testclient import TestClient

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "synthetic_xamn_export.json"


def test_correlation_graph_and_timeline(api_client: TestClient) -> None:
    case_id = api_client.post(
        "/api/v1/cases",
        json={"case_number": "CASE-2026-700", "title": "Graph & Timeline Test"},
    ).json()["id"]
    ext_id = api_client.post(
        f"/api/v1/cases/{case_id}/extractions",
        data={"extraction_name": "Graph_Fixture"},
        files={"files": ("synthetic_xamn_export.json", FIXTURE_PATH.read_bytes(), "application/json")},
    ).json()["extraction"]["id"]
    api_client.post(f"/api/v1/extractions/{ext_id}/process")

    corr_resp = api_client.post(f"/api/v1/cases/{case_id}/correlate")
    assert corr_resp.status_code == 200

    graph = api_client.get(f"/api/v1/graph?case_id={case_id}").json()
    assert len(graph["nodes"]) >= 6
    assert len(graph["edges"]) >= 6

    # Verify explicit attachment connection between message XAMN-MSG-0001 and image XAMN-IMG-0006
    explain = api_client.get(
        f"/api/v1/graph/explain?case_id={case_id}&node_a=msg:XAMN-MSG-0001&node_b=media:XAMN-IMG-0006"
    ).json()
    assert explain["connected"] is True
    assert explain["hops"] == 1
    assert explain["path"][0]["method_used"] == "explicit_attachment_relationship"

    # Timeline preserves distinct timestamp types
    timeline = api_client.get(f"/api/v1/timeline?case_id={case_id}").json()
    assert len(timeline) >= 4
    ts_types = {ev["timestamp_type"] for ev in timeline}
    assert {"message_sent_time", "call_time", "media_recording_time"}.issubset(ts_types)
