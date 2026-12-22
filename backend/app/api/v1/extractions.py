"""Extraction upload, inventory, and processing REST API endpoints."""

import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.models.case import Case, Extraction
from app.models.job import ProcessingJob
from app.schemas.extraction import (
    ExtractionResponse,
    InventoryBreakdown,
    ProcessingJobResponse,
)
from app.services.ingestion.ingestion_service import IngestionService

router = APIRouter(tags=["Extractions"])


@router.post(
    "/cases/{case_id}/extractions",
    response_model=dict,
    status_code=status.HTTP_201_CREATED,
)
def upload_extraction(
    case_id: uuid.UUID,
    extraction_name: str = Form(...),
    files: list[UploadFile] = File(...),
    db: Session = Depends(get_db),
) -> dict:
    """Upload an authorized forensic export (and optional media archive) to a case."""
    case = db.get(Case, case_id)
    if not case:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Case not found")
    if not files:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No files uploaded")

    service = IngestionService()
    file_streams = [(f.filename or "upload.bin", f.file) for f in files]
    extraction, job = service.ingest_files(
        db=db,
        case_id=case_id,
        extraction_name=extraction_name,
        files=file_streams,
    )
    return {
        "extraction": ExtractionResponse.model_validate(extraction).model_dump(mode="json"),
        "job": ProcessingJobResponse.model_validate(job).model_dump(mode="json"),
    }


@router.get("/cases/{case_id}/extractions", response_model=list[ExtractionResponse])
def list_case_extractions(
    case_id: uuid.UUID, db: Session = Depends(get_db)
) -> list[Extraction]:
    """List all extractions belonging to a case."""
    return list(
        db.scalars(
            select(Extraction)
            .where(Extraction.case_id == case_id)
            .order_by(Extraction.created_at.desc())
        ).all()
    )


@router.get("/extractions/{extraction_id}", response_model=ExtractionResponse)
def get_extraction(
    extraction_id: uuid.UUID, db: Session = Depends(get_db)
) -> Extraction:
    """Get metadata and status for a single extraction."""
    extraction = db.get(Extraction, extraction_id)
    if not extraction:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Extraction not found")
    return extraction


@router.get("/extractions/{extraction_id}/inventory", response_model=InventoryBreakdown)
def get_extraction_inventory(
    extraction_id: uuid.UUID, db: Session = Depends(get_db)
) -> InventoryBreakdown:
    """Return artefact inventory including processed, pending, failed, and unsupported records."""
    service = IngestionService()
    try:
        return service.get_inventory(db, extraction_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post("/extractions/{extraction_id}/process", response_model=ProcessingJobResponse)
def process_extraction(
    extraction_id: uuid.UUID,
    async_mode: bool = Query(default=False, description="Run via Celery worker if true"),
    db: Session = Depends(get_db),
) -> ProcessingJob:
    """Trigger or resume parsing and normalization for an uploaded extraction."""
    extraction = db.get(Extraction, extraction_id)
    if not extraction:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Extraction not found")

    if async_mode:
        from app.workers.ingestion_tasks import process_extraction_task

        job = ProcessingJob(
            case_id=extraction.case_id,
            extraction_id=extraction.id,
            job_type="extraction_parse",
            status="queued",
        )
        db.add(job)
        db.commit()
        db.refresh(job)
        task = process_extraction_task.delay(str(extraction.id), str(job.id))
        job.celery_task_id = task.id
        db.commit()
        db.refresh(job)
        return job

    service = IngestionService()
    return service.process_extraction(db=db, extraction_id=extraction.id)
