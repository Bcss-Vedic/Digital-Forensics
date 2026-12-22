"""Pydantic schemas for Extraction, Inventory, and ProcessingJob."""

import uuid
from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field


class ExtractionResponse(BaseModel):
    """Extraction metadata and status response."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    case_id: uuid.UUID
    device_id: Optional[uuid.UUID]
    extraction_name: str
    source_format: str
    parser_adapter: Optional[str]
    parser_version: Optional[str]
    status: str
    manifest_path: Optional[str]
    summary_stats_json: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class InventoryBreakdown(BaseModel):
    """Artefact inventory breakdown for an extraction."""

    extraction_id: uuid.UUID
    case_id: uuid.UUID
    status: str
    source_format: str
    parser_adapter: Optional[str]
    parser_version: Optional[str]
    total_files: int
    corrupt_files: int
    total_records: int
    status_counts: dict[str, int]
    type_counts: dict[str, int]
    unsupported_records: list[dict[str, Any]] = Field(default_factory=list)
    failed_records: list[dict[str, Any]] = Field(default_factory=list)


class ProcessingJobResponse(BaseModel):
    """Background processing job status response."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    case_id: uuid.UUID
    extraction_id: Optional[uuid.UUID]
    celery_task_id: Optional[str]
    job_type: str
    status: str
    total_items: int
    processed_items: int
    failed_items: int
    error_message: Optional[str]
    checkpoint_json: dict[str, Any]
    created_at: datetime
    updated_at: datetime
