"""Case management REST API endpoints."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.models.case import Case
from app.models.job import AuditLog
from app.schemas.case import CaseCreate, CaseResponse, CaseUpdate

router = APIRouter(prefix="/cases", tags=["Cases"])


@router.post("", response_model=CaseResponse, status_code=status.HTTP_201_CREATED)
def create_case(payload: CaseCreate, db: Session = Depends(get_db)) -> Case:
    """Create a new forensic investigation case."""
    existing = db.scalar(select(Case).where(Case.case_number == payload.case_number))
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Case number '{payload.case_number}' already exists.",
        )

    case = Case(
        case_number=payload.case_number,
        title=payload.title,
        description=payload.description,
        metadata_json=payload.metadata_json,
    )
    db.add(case)
    db.flush()
    db.add(
        AuditLog(
            case_id=case.id,
            action="case_created",
            resource_type="case",
            resource_id=str(case.id),
            details_json={"case_number": case.case_number, "title": case.title},
        )
    )
    db.commit()
    db.refresh(case)
    return case


@router.get("", response_model=list[CaseResponse])
def list_cases(db: Session = Depends(get_db)) -> list[Case]:
    """List all investigation cases ordered by creation time descending."""
    return list(db.scalars(select(Case).order_by(Case.created_at.desc())).all())


@router.get("/{case_id}", response_model=CaseResponse)
def get_case(case_id: uuid.UUID, db: Session = Depends(get_db)) -> Case:
    """Retrieve a single case by ID."""
    case = db.get(Case, case_id)
    if not case:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Case not found")
    return case


@router.patch("/{case_id}", response_model=CaseResponse)
def update_case(
    case_id: uuid.UUID, payload: CaseUpdate, db: Session = Depends(get_db)
) -> Case:
    """Update case metadata or status."""
    case = db.get(Case, case_id)
    if not case:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Case not found")

    if payload.title is not None:
        case.title = payload.title
    if payload.description is not None:
        case.description = payload.description
    if payload.status is not None:
        case.status = payload.status
    if payload.metadata_json is not None:
        case.metadata_json = payload.metadata_json

    db.add(
        AuditLog(
            case_id=case.id,
            action="case_updated",
            resource_type="case",
            resource_id=str(case.id),
            details_json=payload.model_dump(exclude_none=True),
        )
    )
    db.commit()
    db.refresh(case)
    return case
