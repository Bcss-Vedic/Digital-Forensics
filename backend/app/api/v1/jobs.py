"""Processing job status REST API endpoints."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.models.job import ProcessingJob
from app.schemas.extraction import ProcessingJobResponse

router = APIRouter(prefix="/jobs", tags=["Jobs"])


@router.get("/{job_id}", response_model=ProcessingJobResponse)
def get_job_status(job_id: uuid.UUID, db: Session = Depends(get_db)) -> ProcessingJob:
    """Return status and checkpoint progress for a background processing job."""
    job = db.get(ProcessingJob, job_id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    return job
