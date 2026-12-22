"""Pydantic schemas for Evidence Explorer endpoints."""

import uuid
from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict


class EvidenceRecordResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    case_id: uuid.UUID
    extraction_id: uuid.UUID
    device_id: Optional[uuid.UUID]
    source_application: Optional[str]
    original_source_record_id: str
    original_file_reference: Optional[str]
    evidence_type: str
    original_timestamp_raw: Optional[str]
    normalized_timestamp_utc: Optional[datetime]
    source_timezone: Optional[str]
    attachment_references_json: list[Any]
    sha256_hash: Optional[str]
    parser_version: str
    processing_status: str
    raw_metadata_json: dict[str, Any]


class MessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    case_id: uuid.UUID
    conversation_id: uuid.UUID
    evidence_record_id: uuid.UUID
    original_source_record_id: str
    source_application: Optional[str]
    sender: Optional[str]
    recipient: Optional[str]
    body: Optional[str]
    language: Optional[str]
    sent_at_raw: Optional[str]
    sent_at_utc: Optional[datetime]
    attachments_json: list[Any]


class ConversationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    case_id: uuid.UUID
    extraction_id: uuid.UUID
    source_conversation_id: str
    source_application: Optional[str]
    title: Optional[str]
    participants_json: list[Any]
    message_count: int
    started_at_utc: Optional[datetime]
    ended_at_utc: Optional[datetime]


class ConversationDetailResponse(ConversationResponse):
    messages: list[MessageResponse]


class PhoneNumberResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    raw_number: str
    normalized_number: str


class ContactResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    case_id: uuid.UUID
    evidence_record_id: uuid.UUID
    original_source_record_id: str
    display_name: Optional[str]
    emails_json: list[Any]
    accounts_json: list[Any]
    phone_numbers: list[PhoneNumberResponse]


class CallLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    case_id: uuid.UUID
    evidence_record_id: uuid.UUID
    original_source_record_id: str
    direction: str
    caller: Optional[str]
    callee: Optional[str]
    duration_seconds: Optional[int]
    call_time_raw: Optional[str]
    call_time_utc: Optional[datetime]


class MediaAssetResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    case_id: uuid.UUID
    evidence_record_id: uuid.UUID
    original_source_record_id: str
    media_type: str
    file_reference: Optional[str]
    sha256_hash: Optional[str]
    ocr_text: Optional[str]
    visual_observations: Optional[str]
    metadata_json: dict[str, Any]
    recorded_at_utc: Optional[datetime]


class DocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    case_id: uuid.UUID
    evidence_record_id: uuid.UUID
    original_source_record_id: str
    file_reference: Optional[str]
    document_type: Optional[str]
    title: Optional[str]
    page_count: int
    metadata_json: dict[str, Any]
