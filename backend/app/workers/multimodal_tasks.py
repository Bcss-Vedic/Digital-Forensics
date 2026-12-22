"""Celery tasks and service runner for Phase 6 multimodal agents."""

import uuid
from pathlib import Path
from typing import Optional

from sqlalchemy.orm import Session

from app.agents.audio_agent.agent import AudioAgent
from app.agents.contact_call_agent.agent import ContactCallAgent
from app.agents.document_agent.agent import DocumentAgent
from app.agents.image_agent.agent import ImageOCRAgent
from app.agents.video_agent.agent import VideoAgent
from app.database.session import SessionLocal
from app.models.job import ProcessingJob
from app.services.search.indexing_service import CaseIndexingService
from app.workers.celery_app import celery_app


def run_multimodal_pipeline(
    db: Session, case_id: uuid.UUID, base_dir: Optional[Path] = None
) -> dict:
    """Run Image/OCR, Audio, Video, Document, and Contact/Call agents for a case."""
    img_out = ImageOCRAgent().analyze_case(db, case_id, base_dir)
    aud_out = AudioAgent().analyze_case(db, case_id, base_dir)
    vid_out = VideoAgent().analyze_case(db, case_id, base_dir)
    doc_out = DocumentAgent().analyze_case(db, case_id, base_dir)
    cnt_out = ContactCallAgent().analyze_case(db, case_id)
    db.commit()
    index_stats = CaseIndexingService().index_case(db, case_id)
    return {
        "case_id": str(case_id),
        "images_analyzed": len(img_out),
        "audio_analyzed": len(aud_out),
        "videos_analyzed": len(vid_out),
        "documents_analyzed": len(doc_out),
        "contact_call_summary": cnt_out.observation,
        "vector_indexed": index_stats,
    }


@celery_app.task(name="multimodal.analyze_case", bind=True)
def analyze_case_multimodal_task(self, case_id: str, job_id: str | None = None) -> dict:
    """Execute multimodal specialist agents asynchronously via Celery."""
    db = SessionLocal()
    try:
        cid = uuid.UUID(case_id)
        job = db.get(ProcessingJob, uuid.UUID(job_id)) if job_id else None
        if job:
            job.status = "running"
            db.commit()
        result = run_multimodal_pipeline(db, cid)
        if job:
            job.status = "completed"
            job.checkpoint_json = result
            db.commit()
        return result
    finally:
        db.close()
