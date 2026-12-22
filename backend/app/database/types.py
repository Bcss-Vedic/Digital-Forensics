"""Portable SQLAlchemy column types supporting PostgreSQL (UUID/JSONB) and SQLite."""

from sqlalchemy import JSON, Uuid
from sqlalchemy.dialects.postgresql import JSONB

PortableUUID = Uuid(as_uuid=True)
PortableJSON = JSON().with_variant(JSONB(astext_type=None), "postgresql")
