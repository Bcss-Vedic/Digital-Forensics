"""Indexes all case content (messages, OCR, visual observations, transcripts, documents) into Qdrant."""

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.models.artefacts import (
    AudioTranscript,
    Document,
    DocumentPage,
    MediaAsset,
    Message,
    VideoFrame,
)
from app.models.graph import Entity, EntityRelationship
from app.services.connections import check_qdrant_connection
from app.services.search.vector_store import CaseVectorStore

logger = get_logger(__name__)

BATCH_SIZE = 200


class CaseIndexingService:
    """Collects all searchable case content and upserts embeddings into Qdrant."""

    def __init__(self, vector_store: CaseVectorStore | None = None) -> None:
        self.vector_store = vector_store or CaseVectorStore()

    def _point_id(self, namespace: str, raw_id: object) -> str:
        return str(uuid.uuid5(uuid.NAMESPACE_DNS, f"{namespace}:{raw_id}"))

    def index_case(self, db: Session, case_id: uuid.UUID) -> dict[str, int]:
        """Idempotently index all messages, media OCR/VLM, transcripts, and document pages for a case."""
        if not check_qdrant_connection().healthy:
            logger.warning("qdrant_offline_skipping_indexing", case_id=str(case_id))
            return {"indexed": 0, "skipped_reason": 1}

        items: list[dict[str, Any]] = []

        # 1. Messages
        messages = db.scalars(select(Message).where(Message.case_id == case_id)).all()
        for m in messages:
            if not m.body or not m.body.strip():
                continue
            items.append(
                {
                    "point_id": self._point_id("message", m.id),
                    "evidence_record_id": m.evidence_record_id,
                    "original_source_record_id": m.original_source_record_id,
                    "evidence_type": "message",
                    "text": f"[{m.original_source_record_id}] {m.sender or ''} -> {m.recipient or ''}: {m.body}",
                }
            )

        # 2. Media OCR & Visual Observations
        media_assets = db.scalars(select(MediaAsset).where(MediaAsset.case_id == case_id)).all()
        media_map = {m.id: m for m in media_assets}
        for ma in media_assets:
            combined = " ".join(
                part for part in (ma.ocr_text, ma.visual_observations) if part and part.strip()
            )
            if not combined:
                continue
            items.append(
                {
                    "point_id": self._point_id("media_asset", ma.id),
                    "evidence_record_id": ma.evidence_record_id,
                    "original_source_record_id": ma.original_source_record_id,
                    "evidence_type": f"{ma.media_type}_observation",
                    "text": f"[{ma.original_source_record_id}] {combined}",
                }
            )

        # 3. Audio & Video Transcripts
        transcripts = db.scalars(select(AudioTranscript).where(AudioTranscript.case_id == case_id)).all()
        for tr in transcripts:
            if not tr.full_text or not tr.full_text.strip():
                continue
            ma = media_map.get(tr.media_asset_id)
            items.append(
                {
                    "point_id": self._point_id("transcript", tr.id),
                    "evidence_record_id": ma.evidence_record_id if ma else tr.media_asset_id,
                    "original_source_record_id": ma.original_source_record_id if ma else str(tr.media_asset_id),
                    "evidence_type": "audio_transcript",
                    "text": tr.full_text,
                }
            )

        # 4. Video Frame OCR & Observations
        frames = db.scalars(select(VideoFrame).where(VideoFrame.case_id == case_id)).all()
        for fr in frames:
            combined = " ".join(
                part for part in (fr.ocr_text, fr.observation)
                if part and part.strip() and part.strip() != "Extracted keyframe"
            )
            if not combined:
                continue
            ma = media_map.get(fr.media_asset_id)
            items.append(
                {
                    "point_id": self._point_id("video_frame", fr.id),
                    "evidence_record_id": ma.evidence_record_id if ma else fr.media_asset_id,
                    "original_source_record_id": ma.original_source_record_id if ma else str(fr.media_asset_id),
                    "evidence_type": "video_frame",
                    "text": f"[{fr.timestamp_seconds}s] {combined}",
                }
            )

        # 5. Document Pages
        docs = db.scalars(select(Document).where(Document.case_id == case_id)).all()
        doc_map = {d.id: d for d in docs}
        pages = db.scalars(select(DocumentPage).where(DocumentPage.case_id == case_id)).all()
        for pg in pages:
            if not pg.extracted_text or not pg.extracted_text.strip():
                continue
            doc = doc_map.get(pg.document_id)
            items.append(
                {
                    "point_id": self._point_id("document_page", pg.id),
                    "evidence_record_id": doc.evidence_record_id if doc else pg.document_id,
                    "original_source_record_id": doc.original_source_record_id if doc else str(pg.document_id),
                    "evidence_type": "document_page",
                    "text": f"[Page {pg.page_number}] {pg.extracted_text}",
                }
            )

        # 6. Knowledge Graph Entities (for GraphRAG semantic entry points)
        entities = db.scalars(select(Entity).where(Entity.case_id == case_id)).all()
        for ent in entities:
            first_ev = ent.source_evidence_ids_json[0] if ent.source_evidence_ids_json else ent.id
            items.append(
                {
                    "point_id": self._point_id("graph_entity", ent.id),
                    "evidence_record_id": first_ev,
                    "original_source_record_id": f"{ent.entity_type}:{ent.canonical_value}",
                    "evidence_type": "graph_entity",
                    "text": f"[Entity {ent.entity_type}] {ent.display_label} ({ent.canonical_value})",
                }
            )

        # 7. Knowledge Graph Relationships (for GraphRAG semantic entry points)
        rels = db.scalars(select(EntityRelationship).where(EntityRelationship.case_id == case_id)).all()
        for rel in rels:
            first_ev = rel.supporting_evidence_ids_json[0] if rel.supporting_evidence_ids_json else rel.id
            items.append(
                {
                    "point_id": self._point_id("graph_rel", rel.id),
                    "evidence_record_id": first_ev,
                    "original_source_record_id": rel.source_node,
                    "evidence_type": "graph_relationship",
                    "text": f"[{rel.source_node} -({rel.relationship_type})-> {rel.target_node}] {rel.explanation}",
                }
            )

        total_upserted = 0
        for i in range(0, len(items), BATCH_SIZE):
            batch = items[i : i + BATCH_SIZE]
            total_upserted += self.vector_store.upsert_records(case_id, batch)

        logger.info("case_vector_indexing_complete", case_id=str(case_id), indexed=total_upserted)
        return {"indexed": total_upserted}
