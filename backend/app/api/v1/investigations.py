"""Investigation AI Ask, Findings Review, and Terminology Explorer REST APIs."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.models.case import Case
from app.models.investigation import Finding, TerminologyCandidate
from app.models.job import AuditLog, ProcessingJob
from app.schemas.agents import (
    FindingResponse,
    FindingReviewRequest,
    InvestigationAskRequest,
    TerminologyCreateRequest,
    TerminologyResponse,
)
from app.services.search.indexing_service import CaseIndexingService
from app.services.search.vector_store import CaseVectorStore
from app.workers.multimodal_tasks import analyze_case_multimodal_task, run_multimodal_pipeline
from app.workflows.investigation_graph import InvestigationWorkflow

router = APIRouter(tags=["Investigation & Findings"])


@router.post("/investigations/ask")
def ask_investigation(
    payload: InvestigationAskRequest, db: Session = Depends(get_db)
) -> dict:
    """Run the specialist AI investigation workflow for a case-scoped question."""
    case = db.get(Case, payload.case_id)
    if not case:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Case not found")

    workflow = InvestigationWorkflow()
    run_id, findings = workflow.run(db, payload.case_id, payload.question)
    return {
        "processing_run_id": run_id,
        "case_id": str(payload.case_id),
        "question": payload.question,
        "findings": [FindingResponse.model_validate(f).model_dump(mode="json") for f in findings],
    }


@router.get("/findings", response_model=list[FindingResponse])
def list_findings(
    case_id: uuid.UUID = Query(...),
    decision: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> list[Finding]:
    """List draft and reviewed findings for a case."""
    stmt = select(Finding).where(Finding.case_id == case_id)
    if decision:
        stmt = stmt.where(Finding.examiner_decision == decision)
    return list(db.scalars(stmt.order_by(Finding.created_at.desc())).all())


@router.get("/findings/{finding_id}", response_model=FindingResponse)
def get_finding(finding_id: uuid.UUID, db: Session = Depends(get_db)) -> Finding:
    """Retrieve a single finding by ID."""
    finding = db.get(Finding, finding_id)
    if not finding:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Finding not found")
    return finding


@router.post("/findings/{finding_id}/review", response_model=FindingResponse)
def review_finding(
    finding_id: uuid.UUID,
    payload: FindingReviewRequest,
    db: Session = Depends(get_db),
) -> Finding:
    """Record an authorized examiner's decision on a draft AI finding."""
    finding = db.get(Finding, finding_id)
    if not finding:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Finding not found")

    finding.examiner_decision = payload.decision
    if payload.examiner_notes is not None:
        finding.examiner_notes = payload.examiner_notes
    if payload.amended_observation is not None:
        finding.neutral_observation = payload.amended_observation

    db.add(
        AuditLog(
            case_id=finding.case_id,
            action="finding_reviewed",
            resource_type="finding",
            resource_id=str(finding.id),
            details_json=payload.model_dump(exclude_none=True),
        )
    )
    db.commit()
    db.refresh(finding)
    return finding


@router.get("/terminology", response_model=list[TerminologyResponse])
def list_terminology(
    case_id: uuid.UUID = Query(...),
    db: Session = Depends(get_db),
) -> list[TerminologyCandidate]:
    """List contextual terminology candidates for a case."""
    return list(
        db.scalars(
            select(TerminologyCandidate)
            .where(TerminologyCandidate.case_id == case_id)
            .order_by(TerminologyCandidate.frequency.desc())
        ).all()
    )


@router.post("/terminology", response_model=TerminologyResponse, status_code=status.HTTP_201_CREATED)
def add_terminology_candidate(
    payload: TerminologyCreateRequest, db: Session = Depends(get_db)
) -> TerminologyCandidate:
    """Allow an investigator to add a case-specific terminology candidate."""
    term = TerminologyCandidate(
        case_id=payload.case_id,
        term=payload.term,
        language=payload.language,
        frequency=max(1, len(payload.supporting_examples)),
        possible_meanings_json=payload.possible_meanings,
        supporting_examples_json=payload.supporting_examples,
        alternative_interpretations_json=payload.alternative_interpretations,
        examiner_notes=payload.examiner_notes,
        review_status=payload.review_status,
    )
    db.add(term)
    db.commit()
    db.refresh(term)
    return term


@router.post("/terminology/{term_id}/review", response_model=TerminologyResponse)
def review_terminology(
    term_id: uuid.UUID,
    review_status: str = Query(..., pattern="^(pending|accepted|rejected)$"),
    examiner_notes: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> TerminologyCandidate:
    """Accept, reject, or update notes on a terminology candidate."""
    term = db.get(TerminologyCandidate, term_id)
    if not term:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Term not found")
    term.review_status = review_status
    if examiner_notes is not None:
        term.examiner_notes = examiner_notes
    db.commit()
    db.refresh(term)
    return term


@router.post("/cases/{case_id}/analyze-multimodal")
def trigger_multimodal_analysis(
    case_id: uuid.UUID,
    async_mode: bool = Query(default=False, description="Dispatch to Celery GPU worker if true"),
    db: Session = Depends(get_db),
) -> dict:
    """Run multimodal specialist agents (Image/OCR, Audio, Video, Document, Contact/Call)."""
    case = db.get(Case, case_id)
    if not case:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Case not found")

    if async_mode:
        job = ProcessingJob(
            case_id=case_id,
            job_type="multimodal_analysis",
            status="queued",
        )
        db.add(job)
        db.commit()
        db.refresh(job)
        task = analyze_case_multimodal_task.delay(str(case_id), str(job.id))
        job.celery_task_id = task.id
        db.commit()
        return {"job_id": str(job.id), "celery_task_id": task.id, "status": "queued"}

    return run_multimodal_pipeline(db, case_id)


@router.post("/cases/{case_id}/index-vectors")
def index_case_vectors(
    case_id: uuid.UUID, db: Session = Depends(get_db)
) -> dict:
    """Index all case messages, OCR, visual observations, transcripts, and docs into Qdrant."""
    case = db.get(Case, case_id)
    if not case:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Case not found")
    return CaseIndexingService().index_case(db, case_id)


@router.get("/search/semantic")
def semantic_search_case(
    case_id: uuid.UUID = Query(...),
    q: str = Query(..., min_length=2),
    limit: int = Query(default=20, ge=1, le=100),
) -> list[dict]:
    """Run case-filtered semantic search in Qdrant."""
    return CaseVectorStore().search_case(case_id=case_id, query=q, limit=limit)
