"""API v1 router aggregation."""

from fastapi import APIRouter

from app.api.v1.ai import router as ai_router
from app.api.v1.auth import router as auth_router
from app.api.v1.cases import router as cases_router
from app.api.v1.explorer import router as explorer_router
from app.api.v1.extractions import router as extractions_router
from app.api.v1.graph import router as graph_router
from app.api.v1.health import router as health_router
from app.api.v1.investigations import router as investigations_router
from app.api.v1.jobs import router as jobs_router
from app.api.v1.reports import router as reports_router

api_v1_router = APIRouter()
api_v1_router.include_router(health_router)
api_v1_router.include_router(auth_router)
api_v1_router.include_router(cases_router)
api_v1_router.include_router(extractions_router)
api_v1_router.include_router(jobs_router)
api_v1_router.include_router(explorer_router)
api_v1_router.include_router(ai_router)
api_v1_router.include_router(investigations_router)
api_v1_router.include_router(graph_router)
api_v1_router.include_router(reports_router)
