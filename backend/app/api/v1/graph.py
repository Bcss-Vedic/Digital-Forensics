"""Knowledge Graph, Correlation, and Timeline REST API endpoints."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.agents.correlation_agent.agent import CorrelationAgent
from app.agents.entity_event_agent.agent import EntityEventAgent
from app.database.session import get_db
from app.models.case import Case
from app.services.graph.graph_engine import KnowledgeGraphEngine, TimelineService

router = APIRouter(tags=["Knowledge Graph & Timeline"])


@router.post("/cases/{case_id}/correlate")
def run_case_correlation(case_id: uuid.UUID, db: Session = Depends(get_db)) -> dict:
    """Extract entities/events and correlate evidence across artefacts for a case."""
    case = db.get(Case, case_id)
    if not case:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Case not found")

    ee_out = EntityEventAgent().extract_for_case(db, case_id)
    corr_out = CorrelationAgent().correlate_case(db, case_id)
    db.commit()
    return {
        "case_id": str(case_id),
        "entity_event_summary": ee_out.observation,
        "correlation_summary": corr_out.observation,
    }


@router.get("/graph")
def get_case_graph(
    case_id: uuid.UUID = Query(...), db: Session = Depends(get_db)
) -> dict:
    """Return nodes and provenance-backed edges for a case."""
    return KnowledgeGraphEngine().get_case_graph(db, case_id)


@router.get("/graph/explain")
def explain_graph_connection(
    case_id: uuid.UUID = Query(...),
    node_a: str = Query(...),
    node_b: str = Query(...),
    db: Session = Depends(get_db),
) -> dict:
    """Explain how two entities or evidence nodes are connected."""
    return KnowledgeGraphEngine().explain_connection(db, case_id, node_a, node_b)


@router.get("/timeline")
def get_case_timeline(
    case_id: uuid.UUID = Query(...), db: Session = Depends(get_db)
) -> list[dict]:
    """Return chronological events with distinct timestamp types."""
    return TimelineService().get_case_timeline(db, case_id)
