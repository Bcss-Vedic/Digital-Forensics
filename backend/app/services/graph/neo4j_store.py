"""Neo4j Knowledge Graph Store enforcing case-level isolation and Cypher traversal."""

import uuid
from typing import Any

from app.core.config import get_settings
from app.core.logging import get_logger
from app.services.connections import get_neo4j_driver

logger = get_logger(__name__)


class Neo4jGraphStore:
    """Local Neo4j store for forensic entity/evidence graphs and multi-hop Cypher queries."""

    def __init__(self) -> None:
        self.settings = get_settings()

    def _run_read(self, query: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        driver = get_neo4j_driver()
        try:
            with driver.session(database=self.settings.neo4j_database) as session:
                result = session.run(query, params)
                return [record.data() for record in result]
        finally:
            driver.close()

    def _run_write(self, query: str, params: dict[str, Any]) -> None:
        driver = get_neo4j_driver()
        try:
            with driver.session(database=self.settings.neo4j_database) as session:
                session.run(query, params).consume()
        finally:
            driver.close()

    def ensure_schema(self) -> None:
        """Create indexes for fast case-scoped node lookups."""
        self._run_write(
            "CREATE INDEX evidence_node_case_idx IF NOT EXISTS "
            "FOR (n:EvidenceNode) ON (n.case_id, n.node_id)",
            {},
        )

    def sync_case_relationships(
        self, case_id: uuid.UUID, relationships: list[dict[str, Any]]
    ) -> int:
        """Idempotently upsert nodes and provenance-backed edges for a case into Neo4j."""
        if not relationships:
            return 0
        self.ensure_schema()
        cid = str(case_id)
        rows = []
        for r in relationships:
            src = str(r["source_node"])
            tgt = str(r["target_node"])
            src_prefix, _, src_label = src.partition(":")
            tgt_prefix, _, tgt_label = tgt.partition(":")
            rows.append(
                {
                    "id": str(r["id"]),
                    "case_id": cid,
                    "source_node": src,
                    "source_type": src_prefix,
                    "source_label": src_label or src,
                    "target_node": tgt,
                    "target_type": tgt_prefix,
                    "target_label": tgt_label or tgt,
                    "relationship_type": str(r["relationship_type"]),
                    "explanation": str(r["explanation"]),
                    "method_used": str(r["method_used"]),
                    "confidence": str(r.get("confidence", "moderate")),
                    "is_explicit": bool(r.get("is_explicit", False)),
                    "supporting_evidence_ids": [
                        str(e) for e in (r.get("supporting_evidence_ids") or [])
                    ],
                }
            )

        cypher = """
        UNWIND $rows AS row
        MERGE (s:EvidenceNode {case_id: row.case_id, node_id: row.source_node})
        ON CREATE SET s.node_type = row.source_type, s.label = row.source_label
        MERGE (t:EvidenceNode {case_id: row.case_id, node_id: row.target_node})
        ON CREATE SET t.node_type = row.target_type, t.label = row.target_label
        MERGE (s)-[rel:RELATES_TO {
            case_id: row.case_id,
            rel_id: row.id,
            relationship_type: row.relationship_type
        }]->(t)
        SET rel.explanation = row.explanation,
            rel.method_used = row.method_used,
            rel.confidence = row.confidence,
            rel.is_explicit = row.is_explicit,
            rel.supporting_evidence_ids = row.supporting_evidence_ids
        """
        self._run_write(cypher, {"rows": rows})
        logger.info("neo4j_case_graph_synced", case_id=cid, edges=len(rows))
        return len(rows)

    def get_case_graph(self, case_id: uuid.UUID) -> dict[str, Any]:
        """Return all nodes and edges for a case from Neo4j."""
        cid = str(case_id)
        records = self._run_read(
            """
            MATCH (s:EvidenceNode {case_id: $case_id})-[rel:RELATES_TO {case_id: $case_id}]->(t:EvidenceNode {case_id: $case_id})
            RETURN s.node_id AS source_id, s.node_type AS source_type, s.label AS source_label,
                   t.node_id AS target_id, t.node_type AS target_type, t.label AS target_label,
                   rel.rel_id AS rel_id, rel.relationship_type AS relationship_type,
                   rel.explanation AS explanation, rel.method_used AS method_used,
                   rel.confidence AS confidence, rel.is_explicit AS is_explicit,
                   rel.supporting_evidence_ids AS supporting_evidence_ids
            """,
            {"case_id": cid},
        )
        nodes_map: dict[str, dict[str, Any]] = {}
        edges: list[dict[str, Any]] = []
        for rec in records:
            nodes_map.setdefault(
                rec["source_id"],
                {
                    "id": rec["source_id"],
                    "type": rec["source_type"],
                    "label": rec["source_label"],
                },
            )
            nodes_map.setdefault(
                rec["target_id"],
                {
                    "id": rec["target_id"],
                    "type": rec["target_type"],
                    "label": rec["target_label"],
                },
            )
            edges.append(
                {
                    "id": rec["rel_id"],
                    "source": rec["source_id"],
                    "target": rec["target_id"],
                    "relationship_type": rec["relationship_type"],
                    "explanation": rec["explanation"],
                    "method_used": rec["method_used"],
                    "confidence": rec["confidence"],
                    "is_explicit": rec["is_explicit"],
                    "supporting_evidence_ids": rec["supporting_evidence_ids"] or [],
                }
            )
        return {"case_id": cid, "nodes": list(nodes_map.values()), "edges": edges}

    def explain_connection(
        self, case_id: uuid.UUID, node_a: str, node_b: str
    ) -> dict[str, Any]:
        """Run Cypher shortestPath between two nodes within the same case."""
        cid = str(case_id)
        records = self._run_read(
            """
            MATCH (a:EvidenceNode {case_id: $case_id, node_id: $node_a}),
                  (b:EvidenceNode {case_id: $case_id, node_id: $node_b}),
                  p = shortestPath((a)-[rels:RELATES_TO*..6]-(b))
            WHERE ALL(r IN rels WHERE r.case_id = $case_id)
            RETURN [r IN rels | {
                id: r.rel_id,
                source: startNode(r).node_id,
                target: endNode(r).node_id,
                relationship_type: r.relationship_type,
                explanation: r.explanation,
                method_used: r.method_used,
                confidence: r.confidence,
                is_explicit: r.is_explicit,
                supporting_evidence_ids: r.supporting_evidence_ids
            }] AS path
            LIMIT 1
            """,
            {"case_id": cid, "node_a": node_a, "node_b": node_b},
        )
        if not records or not records[0].get("path"):
            return {"connected": False, "hops": 0, "path": []}
        path = records[0]["path"]
        return {"connected": True, "hops": len(path), "path": path}

    def get_subgraph(
        self,
        case_id: uuid.UUID,
        seed_node_ids: list[str],
        hops: int = 2,
        limit: int = 40,
    ) -> list[dict[str, Any]]:
        """Retrieve a bounded 1..N-hop neighborhood around seed nodes for Hybrid GraphRAG."""
        if not seed_node_ids:
            return []
        cid = str(case_id)
        safe_hops = max(1, min(hops, 3))
        records = self._run_read(
            f"""
            MATCH (seed:EvidenceNode {{case_id: $case_id}})
            WHERE seed.node_id IN $seed_ids
            MATCH (seed)-[rels:RELATES_TO*1..{safe_hops}]-(neighbor:EvidenceNode {{case_id: $case_id}})
            WHERE ALL(r IN rels WHERE r.case_id = $case_id)
            UNWIND rels AS r
            WITH DISTINCT r
            RETURN r.rel_id AS id,
                   startNode(r).node_id AS source,
                   endNode(r).node_id AS target,
                   r.relationship_type AS relationship_type,
                   r.explanation AS explanation,
                   r.method_used AS method_used,
                   r.confidence AS confidence,
                   r.is_explicit AS is_explicit,
                   r.supporting_evidence_ids AS supporting_evidence_ids
            LIMIT $limit
            """,
            {"case_id": cid, "seed_ids": seed_node_ids, "limit": limit},
        )
        return records
