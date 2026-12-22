"""Knowledge Graph Engine and Timeline Service."""

import uuid
from collections import deque

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.graph import EntityRelationship, Event


class KnowledgeGraphEngine:
    """Builds case-scoped evidence graphs and explains node connections."""

    def get_case_graph(self, db: Session, case_id: uuid.UUID) -> dict:
        rels = db.scalars(
            select(EntityRelationship).where(EntityRelationship.case_id == case_id)
        ).all()

        nodes_map: dict[str, dict] = {}
        edges: list[dict] = []

        for r in rels:
            for node_id in (r.source_node, r.target_node):
                if node_id not in nodes_map:
                    prefix, _, label = node_id.partition(":")
                    nodes_map[node_id] = {
                        "id": node_id,
                        "type": prefix,
                        "label": label or node_id,
                    }
            edges.append(
                {
                    "id": str(r.id),
                    "source": r.source_node,
                    "target": r.target_node,
                    "relationship_type": r.relationship_type,
                    "explanation": r.explanation,
                    "method_used": r.method_used,
                    "confidence": r.confidence,
                    "is_explicit": r.is_explicit,
                    "supporting_evidence_ids": r.supporting_evidence_ids_json,
                }
            )

        return {
            "case_id": str(case_id),
            "nodes": list(nodes_map.values()),
            "edges": edges,
        }

    def explain_connection(
        self, db: Session, case_id: uuid.UUID, node_a: str, node_b: str
    ) -> dict:
        """Find shortest path between two nodes and explain each hop with provenance."""
        graph = self.get_case_graph(db, case_id)
        adj: dict[str, list[tuple[str, dict]]] = {}
        for edge in graph["edges"]:
            adj.setdefault(edge["source"], []).append((edge["target"], edge))
            adj.setdefault(edge["target"], []).append((edge["source"], edge))

        queue: deque[tuple[str, list[dict]]] = deque([(node_a, [])])
        visited = {node_a}
        while queue:
            curr, path = queue.popleft()
            if curr == node_b:
                return {"connected": True, "hops": len(path), "path": path}
            for nxt, edge in adj.get(curr, []):
                if nxt not in visited:
                    visited.add(nxt)
                    queue.append((nxt, [*path, edge]))

        return {"connected": False, "hops": 0, "path": []}


class TimelineService:
    """Returns chronological events while keeping timestamp types strictly separate."""

    def get_case_timeline(self, db: Session, case_id: uuid.UUID) -> list[dict]:
        events = db.scalars(
            select(Event)
            .where(Event.case_id == case_id)
            .order_by(Event.timestamp_utc.asc())
        ).all()
        return [
            {
                "id": str(ev.id),
                "event_type": ev.event_type,
                "timestamp_type": ev.timestamp_type,
                "timestamp_raw": ev.timestamp_raw,
                "timestamp_utc": ev.timestamp_utc.isoformat() if ev.timestamp_utc else None,
                "description": ev.description,
                "evidence_record_id": str(ev.evidence_record_id),
                "original_source_record_id": ev.original_source_record_id,
            }
            for ev in events
        ]
