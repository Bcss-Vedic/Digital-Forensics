"""Phase 3 tests: Evidence Explorer, conversation reconstruction, and exact keyword search."""

from pathlib import Path

from fastapi.testclient import TestClient

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "synthetic_xamn_export.json"


def _ingest_fixture(api_client: TestClient) -> str:
    case_id = api_client.post(
        "/api/v1/cases",
        json={"case_number": "CASE-2026-300", "title": "Explorer Test Case"},
    ).json()["id"]
    ext_id = api_client.post(
        f"/api/v1/cases/{case_id}/extractions",
        data={"extraction_name": "Explorer_Fixture"},
        files={"files": ("synthetic_xamn_export.json", FIXTURE_PATH.read_bytes(), "application/json")},
    ).json()["extraction"]["id"]
    api_client.post(f"/api/v1/extractions/{ext_id}/process")
    return case_id


def test_explorer_endpoints_and_exact_search(api_client: TestClient) -> None:
    case_id = _ingest_fixture(api_client)

    # Conversations reconstructed
    convs = api_client.get(f"/api/v1/conversations?case_id={case_id}").json()
    assert len(convs) == 2

    wa_conv = next(c for c in convs if c["source_conversation_id"] == "conv-wa-100")
    assert wa_conv["message_count"] == 2
    detail = api_client.get(f"/api/v1/conversations/{wa_conv['id']}").json()
    assert [m["original_source_record_id"] for m in detail["messages"]] == [
        "XAMN-MSG-0001",
        "XAMN-MSG-0002",
    ]

    # Contacts & normalized phone numbers
    contacts = api_client.get(f"/api/v1/contacts?case_id={case_id}").json()
    assert len(contacts) == 1
    assert contacts[0]["display_name"] == "Rohan Sharma"
    assert contacts[0]["phone_numbers"][0]["normalized_number"] == "+919811112222"

    # Calls
    calls = api_client.get(f"/api/v1/calls?case_id={case_id}").json()
    assert len(calls) == 1
    assert calls[0]["direction"] == "outgoing"
    assert calls[0]["duration_seconds"] == 142

    # Media & Documents
    media = api_client.get(f"/api/v1/media?case_id={case_id}").json()
    assert len(media) == 1
    assert media[0]["media_type"] == "image"

    docs = api_client.get(f"/api/v1/documents?case_id={case_id}").json()
    assert len(docs) == 1
    assert docs[0]["document_type"] == "pdf"

    # Exact keyword search on evidence
    search_res = api_client.get(f"/api/v1/evidence?case_id={case_id}&q=Sector+18").json()
    assert len(search_res) == 1
    assert search_res[0]["original_source_record_id"] == "XAMN-MSG-0001"
