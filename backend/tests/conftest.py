"""Pytest fixtures for backend tests."""

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import app.models  # noqa: F401, E402
from app.core.config import get_settings  # noqa: E402
from app.database.base import Base  # noqa: E402
from app.database.session import get_db  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture()
def client() -> TestClient:
    """Return a FastAPI TestClient instance."""
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def db_session(tmp_path: Path):
    """Provide an isolated in-memory SQLite session and temp storage directories."""
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False, class_=Session)

    settings = get_settings()
    orig_dirs = (
        settings.storage_root,
        settings.originals_dir,
        settings.derivatives_dir,
        settings.thumbnails_dir,
        settings.transcripts_dir,
        settings.reports_dir,
        settings.manifests_dir,
    )
    settings.storage_root = tmp_path / "storage"
    settings.originals_dir = settings.storage_root / "originals"
    settings.derivatives_dir = settings.storage_root / "derivatives"
    settings.thumbnails_dir = settings.storage_root / "thumbnails"
    settings.transcripts_dir = settings.storage_root / "transcripts"
    settings.reports_dir = settings.storage_root / "reports"
    settings.manifests_dir = settings.storage_root / "manifests"
    for d in (
        settings.storage_root,
        settings.originals_dir,
        settings.derivatives_dir,
        settings.thumbnails_dir,
        settings.transcripts_dir,
        settings.reports_dir,
        settings.manifests_dir,
    ):
        d.mkdir(parents=True, exist_ok=True)

    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)
        (
            settings.storage_root,
            settings.originals_dir,
            settings.derivatives_dir,
            settings.thumbnails_dir,
            settings.transcripts_dir,
            settings.reports_dir,
            settings.manifests_dir,
        ) = orig_dirs


@pytest.fixture()
def api_client(db_session: Session) -> TestClient:
    """FastAPI TestClient wired to the isolated in-memory test database."""

    def _override_get_db():
        try:
            yield db_session
        finally:
            pass

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
