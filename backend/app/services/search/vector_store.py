"""Qdrant vector store wrapper enforcing mandatory case-level isolation filters."""

import uuid
from typing import Any, Optional

from qdrant_client.models import Distance, FieldCondition, Filter, MatchValue, PointStruct, VectorParams

from app.agents.terminology_lexicon import expand_query_with_lexicon
from app.core.config import get_settings
from app.services.ai.embedding_service import MultilingualEmbeddingService
from app.services.connections import get_qdrant_client


class CaseVectorStore:
    """Case-scoped semantic indexing and retrieval backed by Qdrant."""

    def __init__(self, embedding_service: Optional[MultilingualEmbeddingService] = None) -> None:
        self.settings = get_settings()
        self.embeddings = embedding_service or MultilingualEmbeddingService()
        self.collection_name = f"{self.settings.qdrant_collection_prefix}evidence"

    def ensure_collection(self) -> None:
        """Create the Qdrant collection if it does not yet exist."""
        client = get_qdrant_client()
        existing = [c.name for c in client.get_collections().collections]
        if self.collection_name not in existing:
            client.create_collection(
                collection_name=self.collection_name,
                vectors_config=VectorParams(
                    size=self.embeddings.dimension,
                    distance=Distance.COSINE,
                ),
            )

    def upsert_records(
        self,
        case_id: uuid.UUID,
        items: list[dict[str, Any]],
    ) -> int:
        """Index text items into Qdrant with mandatory case_id metadata."""
        if not items:
            return 0
        self.ensure_collection()
        texts = [str(item["text"]) for item in items]
        vectors = self.embeddings.embed_texts(texts)

        points = [
            PointStruct(
                id=str(item["point_id"]),
                vector=vec,
                payload={
                    "case_id": str(case_id),
                    "evidence_record_id": str(item["evidence_record_id"]),
                    "original_source_record_id": item["original_source_record_id"],
                    "evidence_type": item["evidence_type"],
                    "text": item["text"],
                },
            )
            for item, vec in zip(items, vectors)
        ]
        client = get_qdrant_client()
        client.upsert(collection_name=self.collection_name, points=points)
        return len(points)

    def search_case(
        self,
        case_id: uuid.UUID,
        query: str,
        limit: int = 10,
        expand_lexicon: bool = True,
    ) -> list[dict[str, Any]]:
        """Semantic search strictly filtered to case_id, optionally expanded with lexicon terms."""
        client = get_qdrant_client()
        effective_query = expand_query_with_lexicon(query) if expand_lexicon else query
        query_vec = self.embeddings.embed_texts([effective_query])[0]
        case_filter = Filter(
            must=[FieldCondition(key="case_id", match=MatchValue(value=str(case_id)))]
        )
        hits = client.query_points(
            collection_name=self.collection_name,
            query=query_vec,
            query_filter=case_filter,
            limit=limit,
        ).points
        return [
            {
                "score": hit.score,
                **(hit.payload or {}),
            }
            for hit in hits
        ]
