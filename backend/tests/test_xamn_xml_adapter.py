"""Tests for streaming XamnExtendedXmlAdapter (ExtendedXML v5.0)."""

import io
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from app.services.parsing.xamn_extended_xml_adapter import XamnExtendedXmlAdapter

SAMPLE_EXTENDED_XML = """<?xml version="1.0" encoding="utf-8"?>
<xryfile xrycoreversion="1.0.175" exporterversion="8.12.0.103" schemaversion="5.0">
  <images>
    <image filename="test.xry" id="0" name="Test Android Logical" type="LOGICAL" xryversion="10.9">
      <views>
        <view type="contacts_view">
          <nodes>
            <node>
              <properties>
                <property type="name">Alice Test</property>
                <property type="related_application">APP_ANDROID_SYSTEM_CONTACTS</property>
                <property type="cell_nr">+919800000001</property>
                <property type="index">1</property>
              </properties>
            </node>
          </nodes>
        </view>
        <view type="sms_view">
          <nodes>
            <node>
              <properties>
                <property type="text_body">Meet at gate 2</property>
                <property type="related_application">APP_ANDROID_SYSTEM_MESSAGES</property>
                <property type="time">2025-03-21T07:00:35.466+00:00</property>
                <property type="time_local">2025-03-21T12:30:35.466+05:30</property>
                <property type="direction">INCOMING</property>
                <property type="index">10</property>
                <property type="related_thread_id">200</property>
              </properties>
              <group type="group_from">
                <property type="telephone">+919800000001</property>
              </group>
            </node>
          </nodes>
        </view>
        <view type="chat_view">
          <nodes>
            <node>
              <properties>
                <property type="text_body">Check the photo</property>
                <property type="related_application">APP_WHATSAPP</property>
                <property type="time">2025-03-21T08:00:00+00:00</property>
                <property type="uid">wa-msg-1</property>
                <property type="related_thread_id">thread-wa-1</property>
              </properties>
              <group type="group_from">
                <property type="matched_name">Alice Test</property>
              </group>
              <group type="group_to">
                <property type="matched_name">Bob Test</property>
              </group>
            </node>
          </nodes>
        </view>
        <view type="calls_view">
          <nodes>
            <node>
              <properties>
                <property type="related_application">APP_ANDROID_SYSTEM_CALLS</property>
                <property type="direction">OUTGOING</property>
                <property type="time">2025-03-21T09:00:00+00:00</property>
                <property type="duration">00:02:15</property>
                <property type="related_thread_id">+919800000001</property>
              </properties>
              <group type="group_to">
                <property type="telephone">+919800000001</property>
              </group>
            </node>
          </nodes>
        </view>
        <view type="pictures_view">
          <nodes>
            <node>
              <properties>
                <property type="file_name">photo_001.jpg</property>
                <property type="modified">2025-03-21T07:55:00+00:00</property>
              </properties>
            </node>
          </nodes>
        </view>
        <view type="polls_view">
          <nodes>
            <node>
              <properties>
                <property type="index">99</property>
              </properties>
            </node>
          </nodes>
        </view>
      </views>
    </image>
  </images>
</xryfile>
"""


def test_xamn_extended_xml_adapter_parses_all_views(tmp_path: Path) -> None:
    xml_dir = tmp_path / "export" / "ExtendedXML"
    xml_dir.mkdir(parents=True)
    (xml_dir / "export.xml").write_text(SAMPLE_EXTENDED_XML, encoding="utf-8")

    media_dir = tmp_path / "export" / "media_pictures_whatsapp" / "File"
    media_dir.mkdir(parents=True)
    (media_dir / "photo_001.jpg").write_bytes(b"FAKEJPEG")

    adapter = XamnExtendedXmlAdapter()
    assert adapter.can_parse(tmp_path) is True

    result = adapter.parse(tmp_path)
    assert result.source_format == "xamn_extended_xml"
    assert len(result.records) == 6

    by_type = {r.evidence_type: r for r in result.records}
    assert by_type["contact"].raw_metadata["phone_numbers"] == ["+919800000001"]
    assert by_type["sms"].raw_metadata["body"] == "Meet at gate 2"
    assert by_type["whatsapp_message"].raw_metadata["sender"] == "Alice Test"
    assert by_type["call_log"].raw_metadata["duration_seconds"] == 135
    assert "photo_001.jpg" in (by_type["image"].original_file_reference or "")
    assert by_type["polls_view"].processing_status == "unsupported"


def test_xamn_extended_xml_zip_end_to_end(api_client: TestClient) -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("export/2025-03-22/ExtendedXML/export.xml", SAMPLE_EXTENDED_XML)
        zf.writestr("export/media_pictures_whatsapp/File/photo_001.jpg", b"FAKEJPEG")

    case_id = api_client.post(
        "/api/v1/cases",
        json={"case_number": "CASE-XAMN-XML-1", "title": "XAMN XML E2E"},
    ).json()["id"]

    upload = api_client.post(
        f"/api/v1/cases/{case_id}/extractions",
        data={"extraction_name": "Real_XAMN_XML"},
        files={"files": ("export.zip", buf.getvalue(), "application/zip")},
    )
    assert upload.status_code == 201
    ext_id = upload.json()["extraction"]["id"]

    proc = api_client.post(f"/api/v1/extractions/{ext_id}/process")
    assert proc.status_code == 200
    assert proc.json()["status"] == "completed"

    inv = api_client.get(f"/api/v1/extractions/{ext_id}/inventory").json()
    assert inv["source_format"] == "xamn_extended_xml"
    assert inv["status_counts"]["processed"] == 5
    assert inv["status_counts"]["unsupported"] == 1
