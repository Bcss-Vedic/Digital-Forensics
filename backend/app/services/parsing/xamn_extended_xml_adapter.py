"""Streaming parser adapter for XAMN ExtendedXML v5.0 exports (<xryfile schemaversion="5.0">)."""

import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Optional

from app.services.parsing.base import (
    ExportParserAdapter,
    ParsedDeviceInfo,
    ParsedEvidenceRecord,
    ParsedExportResult,
    normalize_iso_timestamp,
)

CORE_VIEW_TO_TYPE: dict[str, str] = {
    "contacts_view": "contact",
    "sms_view": "sms",
    "chat_view": "message",
    "calls_view": "call_log",
    "locations_view": "location",
    "pictures_view": "image",
    "audio_view": "audio",
    "video_view": "video",
    "documents_view": "document",
}

PRESERVED_UNSUPPORTED_VIEWS = {
    "polls_view",
    "calendar_events_view",
    "social_groups_view",
    "installed_apps_view",
    "accounts_view",
    "device_accounts_view",
}


def _parse_duration_seconds(raw_duration: Optional[str]) -> Optional[int]:
    """Convert HH:MM:SS duration string to integer seconds."""
    if not raw_duration:
        return None
    parts = raw_duration.strip().split(":")
    try:
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
        if len(parts) == 2:
            return int(parts[0]) * 60 + int(parts[1])
        return int(raw_duration)
    except ValueError:
        return None


class XamnExtendedXmlAdapter(ExportParserAdapter):
    """Streaming XML parser for XAMN ExtendedXML v5.0 exports."""

    adapter_name = "xamn_extended_xml_adapter"
    parser_version = "5.0.0-xamn-xml"
    source_format = "xamn_extended_xml"

    def _find_extended_xml(self, root_path: Path) -> Optional[Path]:
        if root_path.is_file() and root_path.suffix.lower() == ".xml":
            return root_path
        if root_path.is_dir():
            for candidate in sorted(root_path.rglob("*.xml")):
                try:
                    with candidate.open("r", encoding="utf-8", errors="ignore") as f:
                        head = f.read(4096)
                    if "<xryfile " in head:
                        return candidate
                except OSError:
                    continue
        return None

    def can_parse(self, root_path: Path) -> bool:
        xml_file = self._find_extended_xml(root_path)
        if not xml_file:
            return False
        try:
            with xml_file.open("r", encoding="utf-8", errors="ignore") as f:
                head = f.read(4096)
            return "<xryfile " in head
        except OSError:
            return False

    def _index_media_files(self, root_path: Path) -> dict[str, str]:
        """Build a lookup of filename -> relative path under root_path for attachment linking."""
        index: dict[str, str] = {}
        if not root_path.is_dir():
            return index
        for p in root_path.rglob("*"):
            if p.is_file() and p.suffix.lower() != ".xml":
                index.setdefault(p.name, str(p.relative_to(root_path)))
        return index

    def parse(self, root_path: Path) -> ParsedExportResult:
        xml_file = self._find_extended_xml(root_path)
        if not xml_file:
            raise FileNotFoundError(f"No XAMN ExtendedXML file found under {root_path}")

        media_index = self._index_media_files(root_path)
        records: list[ParsedEvidenceRecord] = []
        warnings: list[str] = []
        device_info = ParsedDeviceInfo(device_label="XRY Extracted Device")

        current_view: Optional[str] = None
        view_counters: dict[str, int] = {}
        skipped_bulk_views: dict[str, int] = {}

        context = ET.iterparse(str(xml_file), events=("start", "end"))
        for event, elem in context:
            if event == "start":
                if elem.tag == "image" and not device_info.model:
                    device_info.device_label = elem.attrib.get("name") or device_info.device_label
                    device_info.metadata["xry_image_type"] = elem.attrib.get("type")
                    device_info.metadata["xry_version"] = elem.attrib.get("xryversion")
                elif elem.tag == "view":
                    current_view = elem.attrib.get("type")
                continue

            # event == "end"
            if elem.tag == "view":
                current_view = None
                elem.clear()
                continue

            if elem.tag == "node" and current_view:
                if current_view in {"summary_view", "case_view", "device_overview_view", "general_view"}:
                    elem.clear()
                    continue

                if current_view not in CORE_VIEW_TO_TYPE and current_view not in PRESERVED_UNSUPPORTED_VIEWS:
                    skipped_bulk_views[current_view] = skipped_bulk_views.get(current_view, 0) + 1
                    elem.clear()
                    continue

                idx = view_counters.get(current_view, 0) + 1
                view_counters[current_view] = idx

                rec = self._node_to_record(elem, current_view, idx, xml_file.name, media_index)
                records.append(rec)
                elem.clear()

        if skipped_bulk_views:
            summary = ", ".join(f"{k}: {v}" for k, v in sorted(skipped_bulk_views.items()))
            warnings.append(f"Skipped bulk filesystem/system views ({summary})")

        return ParsedExportResult(
            source_format=self.source_format,
            adapter_name=self.adapter_name,
            parser_version=self.parser_version,
            device=device_info,
            records=records,
            warnings=warnings,
        )

    def _node_to_record(
        self,
        node_elem: ET.Element,
        view_type: str,
        seq_idx: int,
        xml_name: str,
        media_index: dict[str, str],
    ) -> ParsedEvidenceRecord:
        props: dict[str, Any] = {}
        props_elem = node_elem.find("properties")
        if props_elem is not None:
            for prop in props_elem.findall("property"):
                ptype = prop.attrib.get("type")
                if not ptype:
                    continue
                val = (prop.text or "").strip()
                if ptype in props:
                    if isinstance(props[ptype], list):
                        props[ptype].append(val)
                    else:
                        props[ptype] = [props[ptype], val]
                else:
                    props[ptype] = val

        def _extract_group(group_type: str) -> dict[str, str]:
            out: dict[str, str] = {}
            for grp in node_elem.findall("group"):
                if grp.attrib.get("type") == group_type:
                    for p in grp.findall("property"):
                        pt = p.attrib.get("type")
                        if pt and p.text:
                            out[pt] = p.text.strip()
            return out

        group_from = _extract_group("group_from")
        group_to = _extract_group("group_to")

        source_app = props.get("related_application")
        if isinstance(source_app, list):
            source_app = source_app[0]

        raw_id = props.get("uid") or props.get("index")
        source_record_id = f"{view_type}:{raw_id}" if raw_id else f"{view_type}:seq_{seq_idx}"

        raw_ts = props.get("time_local") or props.get("time") or props.get("modified_local") or props.get("modified")
        if isinstance(raw_ts, list):
            raw_ts = raw_ts[0]
        norm_ts = normalize_iso_timestamp(props.get("time") if isinstance(props.get("time"), str) else raw_ts)

        raw_meta: dict[str, Any] = {**props}
        if group_from:
            raw_meta["group_from"] = group_from
        if group_to:
            raw_meta["group_to"] = group_to

        if view_type in PRESERVED_UNSUPPORTED_VIEWS:
            return ParsedEvidenceRecord(
                original_source_record_id=source_record_id,
                evidence_type=view_type,
                source_application=source_app,
                original_file_reference=xml_name,
                original_timestamp_raw=raw_ts,
                normalized_timestamp_utc=norm_ts,
                processing_status="unsupported",
                error_detail=f"Preserved XAMN view '{view_type}'",
                raw_metadata=raw_meta,
            )

        mapped_type = CORE_VIEW_TO_TYPE[view_type]
        if view_type == "chat_view" and source_app and "WHATSAPP" in str(source_app).upper():
            mapped_type = "whatsapp_message"

        file_ref: Optional[str] = None
        attachment_refs: list[str] = []
        if view_type in {"sms_view", "chat_view"}:
            sender = group_from.get("telephone") or group_from.get("matched_name") or group_from.get("facebook_id")
            recipient = group_to.get("telephone") or group_to.get("matched_name") or group_to.get("facebook_id")
            raw_meta["sender"] = sender
            raw_meta["recipient"] = recipient
            raw_meta["body"] = props.get("text_body")
            raw_meta["conversation_id"] = props.get("related_thread_id") or f"{source_app or view_type}:{sender}:{recipient}"

            def _add_attachment(fname: Optional[str]) -> None:
                if not fname:
                    return
                resolved = media_index.get(fname, fname)
                if resolved not in attachment_refs:
                    attachment_refs.append(resolved)

            if isinstance(props.get("file_name"), str):
                _add_attachment(props["file_name"].strip())
            for att in node_elem.findall("./attachments/attachment"):
                for prop in att.findall("property"):
                    if prop.attrib.get("type") == "file_name" and prop.text:
                        _add_attachment(prop.text.strip())
        elif view_type == "contacts_view":
            phones = []
            for key in ("telephone", "cell_nr", "home_nr", "work_nr"):
                val = props.get(key)
                if isinstance(val, list):
                    phones.extend(val)
                elif val:
                    phones.append(val)
            raw_meta["phone_numbers"] = phones
            if props.get("email"):
                raw_meta["emails"] = [props["email"]] if isinstance(props["email"], str) else props["email"]
        elif view_type == "calls_view":
            raw_meta["direction"] = str(props.get("direction") or props.get("call_direction") or "unknown").lower()
            raw_meta["caller"] = group_from.get("telephone") or group_from.get("matched_name")
            raw_meta["callee"] = group_to.get("telephone") or group_to.get("matched_name") or props.get("related_thread_id")
            raw_meta["duration_seconds"] = _parse_duration_seconds(props.get("duration"))
        elif view_type in {"pictures_view", "audio_view", "video_view", "documents_view"}:
            fname = props.get("file_name")
            if isinstance(fname, str) and fname in media_index:
                file_ref = media_index[fname]
            elif isinstance(fname, str):
                file_ref = f"{props.get('file_path', '')}{fname}"

        return ParsedEvidenceRecord(
            original_source_record_id=source_record_id,
            evidence_type=mapped_type,
            source_application=source_app,
            original_file_reference=file_ref or xml_name,
            original_timestamp_raw=raw_ts,
            normalized_timestamp_utc=norm_ts,
            attachment_references=attachment_refs,
            processing_status="pending",
            raw_metadata=raw_meta,
        )
