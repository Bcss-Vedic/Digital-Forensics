"""Parallel Celery tasks and service runner for Phase 6 multimodal agents."""

import uuid
from pathlib import Path
from typing import Optional

from celery import chord, group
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
    """Synchronous runner executing all multimodal agents and indexing into Qdrant."""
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


@celery_app.task(name="multimodal.analyze_images", bind=True)
def analyze_images_task(self, case_id: str) -> dict:
    db = SessionLocal()
    try:
        out = ImageOCRAgent().analyze_case(db, uuid.UUID(case_id))
        db.commit()
        return {"agent": "image_ocr_agent", "count": len(out)}
    finally:
        db.close()


@celery_app.task(name="multimodal.analyze_audio", bind=True)
def analyze_audio_task(self, case_id: str) -> dict:
    db = SessionLocal()
    try:
        out = AudioAgent().analyze_case(db, uuid.UUID(case_id))
        db.commit()
        return {"agent": "audio_agent", "count": len(out)}
    finally:
        db.close()


@celery_app.task(name="multimodal.analyze_video", bind=True)
def analyze_video_task(self, case_id: str) -> dict:
    db = SessionLocal()
    try:
        out = VideoAgent().analyze_case(db, uuid.UUID(case_id))
        db.commit()
        return {"agent": "video_agent", "count": len(out)}
    finally:
        db.close()


@celery_app.task(name="multimodal.analyze_documents", bind=True)
def analyze_documents_task(self, case_id: str) -> dict:
    db = SessionLocal()
    try:
        out = DocumentAgent().analyze_case(db, uuid.UUID(case_id))
        db.commit()
        return {"agent": "document_agent", "count": len(out)}
    finally:
        db.close()


@celery_app.task(name="multimodal.analyze_contacts_calls", bind=True)
def analyze_contacts_calls_task(self, case_id: str) -> dict:
    db = SessionLocal()
    try:
        out = ContactCallAgent().analyze_case(db, uuid.UUID(case_id))
        db.commit()
        return {"agent": "contact_call_agent", "summary": out.observation}
    finally:
        db.close()


@celery_app.task(name="multimodal.finalize_and_index", bind=True)
def finalize_multimodal_index_task(self, results: list, case_id: str, job_id: str | None = None) -> dict:
    """Chord callback: index all extracted content into Qdrant and mark ProcessingJob complete."""
    db = SessionLocal()
    try:
        cid = uuid.UUID(case_id)
        index_stats = CaseIndexingService().index_case(db, cid)
        summary = {"case_id": case_id, "parallel_results": results, "vector_indexed": index_stats}
        if job_id:
            job = db.get(ProcessingJob, uuid.UUID(job_id))
            if job:
                job.status = "completed"
                job.checkpoint_json = summary
                db.commit()
        return summary
    finally:
        db.close()


def dispatch_parallel_multimodal(case_id: uuid.UUID, job_id: uuid.UUID) -> str:
    """Dispatch all 5 multimodal agents in parallel via a Celery chord."""
    cid = str(case_id)
    parallel_tasks = group(
        analyze_images_task.s(cid),
        analyze_audio_task.s(cid),
        analyze_video_task.s(cid),
        analyze_documents_task.s(cid),
        analyze_contacts_calls_task.s(cid),
    )
    workflow = chord(parallel_tasks)(finalize_multimodal_index_task.s(cid, str(job_id)))
    return workflow.id


@celery_app.task(name="multimodal.analyze_case", bind=True)
def analyze_case_multimodal_task(self, case_id: str, job_id: str | None = None) -> dict:
    """Backward-compatible single-task entry point."""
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
