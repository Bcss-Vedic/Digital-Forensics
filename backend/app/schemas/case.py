"""Pydantic schemas for Case management."""

import uuid
from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field


class CaseCreate(BaseModel):
    """Request payload for creating a forensic case."""

    case_number: str = Field(..., min_length=1, max_length=128)
    title: str = Field(..., min_length=1, max_length=255)
    description: Optional[str] = None
    metadata_json: dict[str, Any] = Field(default_factory=dict)


class CaseUpdate(BaseModel):
    """Request payload for updating case metadata."""

    title: Optional[str] = Field(default=None, min_length=1, max_length=255)
    description: Optional[str] = None
    status: Optional[str] = Field(default=None, max_length=32)
    metadata_json: Optional[dict[str, Any]] = None


class CaseResponse(BaseModel):
    """Case response schema."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    case_number: str
    title: str
    description: Optional[str]
    status: str
    lead_examiner_id: Optional[uuid.UUID]
    metadata_json: dict[str, Any]
    created_at: datetime
    updated_at: datetime
