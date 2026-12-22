"""Celery background tasks for resumable evidence ingestion and parsing."""

import uuid

from app.database.session import SessionLocal
from app.services.ingestion.ingestion_service import IngestionService
from app.workers.celery_app import celery_app


@celery_app.task(name="ingestion.process_extraction", bind=True)
def process_extraction_task(self, extraction_id: str, job_id: str | None = None) -> dict:
    """Process an uploaded extraction in the background via Celery."""
    db = SessionLocal()
    try:
        service = IngestionService()
        job = service.process_extraction(
            db=db,
            extraction_id=uuid.UUID(extraction_id),
            job_id=uuid.UUID(job_id) if job_id else None,
        )
        return {
            "job_id": str(job.id),
            "status": job.status,
            "processed_items": job.processed_items,
            "failed_items": job.failed_items,
        }
    finally:
        db.close()
