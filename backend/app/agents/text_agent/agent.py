"""Agent 2: Text and Conversation Specialist Agent."""

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.agents.prompts import get_prompt_registry
from app.core.config import get_settings
from app.models.artefacts import Conversation
from app.schemas.agents import AgentOutput
from app.services.ai.llm_gateway import LocalLLMGateway
from app.services.connections import check_ollama_connection, check_qdrant_connection
from app.services.graph.graph_engine import KnowledgeGraphEngine
from app.services.search.vector_store import CaseVectorStore


class TextConversationAgent:
    """Analyzes complete conversation threads with exact message IDs and source spans."""

    agent_name = "text_conversation_agent"

    def __init__(self, gateway: LocalLLMGateway | None = None) -> None:
        self.settings = get_settings()
        self.gateway = gateway or LocalLLMGateway()

    def analyze(self, db: Session, case_id: uuid.UUID, question: str) -> AgentOutput:
        conversations = db.scalars(
            select(Conversation)
            .options(selectinload(Conversation.messages))
            .where(Conversation.case_id == case_id)
        ).all()

        if not conversations:
            return AgentOutput(
                case_id=case_id,
                agent_name=self.agent_name,
                observation="No conversations found in this case extraction.",
                model_name=self.settings.llm_default_model,
                confidence="high",
                limitations=["No messaging records were present in the database for this case."],
            )

        evidence_ids: list[str] = []
        source_refs: list[str] = []
        supporting: list[dict] = []
        locations: list[str] = []
        context_lines: list[str] = []

        for conv in conversations:
            for msg in conv.messages:
                evidence_ids.append(str(msg.evidence_record_id))
                source_refs.append(msg.original_source_record_id)
                locations.append(f"{conv.source_conversation_id}:{msg.original_source_record_id}")
                supporting.append(
                    {
                        "evidence_record_id": str(msg.evidence_record_id),
                        "original_source_record_id": msg.original_source_record_id,
                        "sender": msg.sender,
                        "recipient": msg.recipient,
                        "timestamp": msg.sent_at_raw,
                        "quote": msg.body,
                    }
                )
                context_lines.append(
                    f"[{msg.original_source_record_id}] ({msg.sent_at_raw}) {msg.sender} -> {msg.recipient}: {msg.body}"
                )

        model_used = self.settings.llm_default_model
        limitations = [
            "Conversation interpretations are AI-assisted draft observations and require examiner verification.",
        ]

        if check_ollama_connection().healthy:
            selected_lines = context_lines[:50]
            graph_lines: list[str] = []
            if check_qdrant_connection().healthy:
                try:
                    hits = CaseVectorStore().search_case(case_id=case_id, query=question, limit=30)
                    semantic_lines = [
                        str(h.get("text")) for h in hits if h.get("text")
                    ]
                    seed_nodes = self._extract_seed_nodes(hits)
                    if seed_nodes:
                        subgraph_edges = KnowledgeGraphEngine().get_subgraph(
                            db, case_id, seed_nodes, hops=2, limit=25
                        )
                        graph_lines = [
                            f"[{e['source']} -({e['relationship_type']}, {e['method_used']})-> {e['target']}] {e['explanation']}"
                            for e in subgraph_edges
                        ]
                    if semantic_lines:
                        selected_lines = semantic_lines + [
                            line for line in context_lines[:20] if line not in semantic_lines
                        ]
                except Exception as exc:
                    limitations.append(f"Hybrid GraphRAG retrieval skipped: {exc}")

            sections = []
            if graph_lines:
                sections.append("=== CONNECTED KNOWLEDGE GRAPH PATHS (1-2 HOPS) ===\n" + "\n".join(graph_lines[:25]))
            sections.append("=== CONVERSATION & SEMANTIC EVIDENCE CONTEXT ===\n" + "\n".join(selected_lines[:50]))

            system_prompt, prompt = get_prompt_registry().render(
                self.agent_name,
                question=question,
                messages_context="\n\n".join(sections),
            )
            try:
                resp = self.gateway.generate(prompt=prompt, system_prompt=system_prompt)
                observation = resp.text
                model_used = resp.model_name
            except Exception as exc:
                observation = self._deterministic_summary(conversations, question)
                limitations.append(f"Local LLM fallback triggered: {exc}")
        else:
            observation = self._deterministic_summary(conversations, question)
            limitations.append(
                "Local Ollama server was unreachable; generated deterministic source-backed thread summary."
            )

        return AgentOutput(
            case_id=case_id,
            agent_name=self.agent_name,
            evidence_ids=evidence_ids,
            original_source_references=source_refs,
            observation=observation,
            supporting_evidence=supporting,
            exact_source_location=locations,
            confidence="moderate",
            model_name=model_used,
            limitations=limitations,
            alternative_explanations=[
                "Messages may be incomplete if deleted or stored in unsupported apps.",
                "Participant identifiers reflect device records, not independently verified real-world identities.",
            ],
        )

    def _extract_seed_nodes(self, hits: list[dict]) -> list[str]:
        """Map Qdrant semantic hits to Knowledge Graph node IDs for 1-2 hop expansion."""
        seeds: list[str] = []
        for h in hits:
            src_id = str(h.get("original_source_record_id") or "")
            ev_type = str(h.get("evidence_type") or "")
            if not src_id:
                continue
            if ev_type == "message":
                seeds.append(f"msg:{src_id}")
            elif ev_type in ("image_observation", "video_observation", "audio_transcript", "video_frame"):
                seeds.append(f"media:{src_id}")
            elif ev_type == "document_page":
                seeds.append(f"doc:{src_id}")
            elif ev_type in ("graph_relationship", "graph_entity"):
                seeds.append(src_id)
        return list(dict.fromkeys(seeds))[:20]

    def _deterministic_summary(self, conversations: list[Conversation], question: str) -> str:
        total_msgs = sum(len(c.messages) for c in conversations)
        threads = ", ".join(
            f"{c.source_conversation_id} ({len(c.messages)} msgs)" for c in conversations
        )
        return (
            f"Reviewed {len(conversations)} conversation thread(s) totaling {total_msgs} message(s) "
            f"[{threads}] in response to: '{question}'. All referenced message IDs and quotes are "
            "attached in supporting_evidence."
        )
