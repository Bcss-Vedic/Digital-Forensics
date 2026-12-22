"""Report generation REST API endpoints."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.services.reporting.report_service import ReportGenerationService

router = APIRouter(prefix="/reports", tags=["Reports"])


class ReportGenerateRequest(BaseModel):
    case_id: uuid.UUID
    include_pending: bool = True
    output_format: str = "markdown"


@router.post("/generate")
def generate_report(
    payload: ReportGenerateRequest, db: Session = Depends(get_db)
) -> dict:
    """Generate a traceable draft investigation report for a case."""
    try:
        return ReportGenerationService().generate_case_report(
            db=db,
            case_id=payload.case_id,
            include_pending=payload.include_pending,
            output_format=payload.output_format,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
