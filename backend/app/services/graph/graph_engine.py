"""Knowledge Graph Engine (Neo4j-backed with PostgreSQL fallback) and Timeline Service."""

import uuid
from collections import deque

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.models.graph import EntityRelationship, Event
from app.services.connections import check_neo4j_connection
from app.services.graph.neo4j_store import Neo4jGraphStore

logger = get_logger(__name__)


class KnowledgeGraphEngine:
    """Builds case-scoped evidence graphs and explains node connections."""

    def __init__(self, neo4j_store: Neo4jGraphStore | None = None) -> None:
        self.neo4j = neo4j_store or Neo4jGraphStore()

    def _edge_dict(self, r: EntityRelationship) -> dict:
        return {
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

    def sync_case_to_neo4j(self, db: Session, case_id: uuid.UUID) -> int:
        """Sync all PostgreSQL EntityRelationship rows for a case into Neo4j."""
        if not check_neo4j_connection().healthy:
            return 0
        rels = db.scalars(
            select(EntityRelationship).where(EntityRelationship.case_id == case_id)
        ).all()
        payload = [
            {
                "id": str(r.id),
                "source_node": r.source_node,
                "target_node": r.target_node,
                "relationship_type": r.relationship_type,
                "explanation": r.explanation,
                "method_used": r.method_used,
                "confidence": r.confidence,
                "is_explicit": r.is_explicit,
                "supporting_evidence_ids": r.supporting_evidence_ids_json,
            }
            for r in rels
        ]
        try:
            return self.neo4j.sync_case_relationships(case_id, payload)
        except Exception as exc:
            logger.warning("neo4j_sync_failed", case_id=str(case_id), error=str(exc))
            return 0

    def get_case_graph(self, db: Session, case_id: uuid.UUID) -> dict:
        if check_neo4j_connection().healthy:
            try:
                graph = self.neo4j.get_case_graph(case_id)
                if graph["edges"]:
                    return graph
            except Exception as exc:
                logger.warning("neo4j_read_fallback_to_pg", case_id=str(case_id), error=str(exc))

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
            edges.append(self._edge_dict(r))

        return {
            "case_id": str(case_id),
            "nodes": list(nodes_map.values()),
            "edges": edges,
        }

    def explain_connection(
        self, db: Session, case_id: uuid.UUID, node_a: str, node_b: str
    ) -> dict:
        """Find shortest path between two nodes and explain each hop with provenance."""
        if check_neo4j_connection().healthy:
            try:
                res = self.neo4j.explain_connection(case_id, node_a, node_b)
                if res["connected"]:
                    return res
            except Exception as exc:
                logger.warning("neo4j_explain_fallback_to_pg", case_id=str(case_id), error=str(exc))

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

    def get_subgraph(
        self,
        db: Session,
        case_id: uuid.UUID,
        seed_node_ids: list[str],
        hops: int = 2,
        limit: int = 40,
    ) -> list[dict]:
        """Return 1..N-hop connected edges around seed nodes for Hybrid GraphRAG."""
        if not seed_node_ids:
            return []
        if check_neo4j_connection().healthy:
            try:
                edges = self.neo4j.get_subgraph(case_id, seed_node_ids, hops=hops, limit=limit)
                if edges:
                    return edges
            except Exception as exc:
                logger.warning("neo4j_subgraph_fallback_to_pg", case_id=str(case_id), error=str(exc))

        # PostgreSQL / in-memory BFS fallback
        graph = self.get_case_graph(db, case_id)
        adj: dict[str, list[tuple[str, dict]]] = {}
        for edge in graph["edges"]:
            adj.setdefault(edge["source"], []).append((edge["target"], edge))
            adj.setdefault(edge["target"], []).append((edge["source"], edge))

        visited_nodes = set(seed_node_ids)
        frontier = set(seed_node_ids)
        collected: dict[str, dict] = {}
        for _ in range(max(1, min(hops, 3))):
            next_frontier: set[str] = set()
            for node in frontier:
                for nxt, edge in adj.get(node, []):
                    collected[edge["id"]] = edge
                    if len(collected) >= limit:
                        return list(collected.values())
                    if nxt not in visited_nodes:
                        visited_nodes.add(nxt)
                        next_frontier.add(nxt)
            frontier = next_frontier
            if not frontier:
                break
        return list(collected.values())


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
