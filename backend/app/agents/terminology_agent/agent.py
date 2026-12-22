"""Agent 3: Contextual Terminology Intelligence Agent."""

import re
import uuid
from collections import Counter

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.artefacts import Message
from app.models.investigation import TerminologyCandidate
from app.schemas.agents import AgentOutput

CURATED_MULTILINGUAL_HINTS: dict[str, dict] = {
    "bhai": {
        "language": "Hindi/Urdu (transliterated)",
        "possible_meanings": ["Brother / friend / informal address"],
        "benign_alternatives": ["Common colloquial greeting among acquaintances or colleagues."],
    },
    "packet": {
        "language": "English / code-switched",
        "possible_meanings": ["Physical parcel / courier package", "Informal item reference"],
        "benign_alternatives": ["Standard e-commerce, courier, or logistics delivery."],
    },
    "ledger": {
        "language": "English",
        "possible_meanings": ["Accounting book / financial record", "Inventory log"],
        "benign_alternatives": ["Routine business bookkeeping or shop inventory tracking."],
    },
}


class ContextualTerminologyAgent:
    """Discovers recurring, slang, or code-switched terms with surrounding context and benign alternatives."""

    agent_name = "contextual_terminology_agent"

    def __init__(self) -> None:
        self.settings = get_settings()

    def analyze(self, db: Session, case_id: uuid.UUID) -> AgentOutput:
        messages = db.scalars(
            select(Message).where(Message.case_id == case_id).order_by(Message.sent_at_utc.asc())
        ).all()

        if not messages:
            return AgentOutput(
                case_id=case_id,
                agent_name=self.agent_name,
                observation="No messages available for terminology analysis.",
                model_name=self.settings.llm_default_model,
                limitations=["No message records exist for this case."],
            )

        token_counts: Counter[str] = Counter()
        token_examples: dict[str, list[dict]] = {}

        for msg in messages:
            if not msg.body:
                continue
            tokens = re.findall(r"[A-Za-z0-9_]+", msg.body.lower())
            for tok in set(tokens):
                if len(tok) < 3:
                    continue
                token_counts[tok] += 1
                token_examples.setdefault(tok, []).append(
                    {
                        "evidence_record_id": str(msg.evidence_record_id),
                        "original_source_record_id": msg.original_source_record_id,
                        "sender": msg.sender,
                        "quote": msg.body,
                    }
                )

        discovered: list[str] = []
        evidence_ids: list[str] = []
        source_refs: list[str] = []
        supporting: list[dict] = []

        for term, hint in CURATED_MULTILINGUAL_HINTS.items():
            if token_counts.get(term, 0) > 0:
                discovered.append(term)
                examples = token_examples.get(term, [])
                for ex in examples:
                    evidence_ids.append(ex["evidence_record_id"])
                    source_refs.append(ex["original_source_record_id"])
                    supporting.append({"term": term, **ex})

                existing = db.scalar(
                    select(TerminologyCandidate).where(
                        TerminologyCandidate.case_id == case_id,
                        TerminologyCandidate.term == term,
                    )
                )
                if not existing:
                    db.add(
                        TerminologyCandidate(
                            case_id=case_id,
                            term=term,
                            language=hint["language"],
                            frequency=token_counts[term],
                            possible_meanings_json=hint["possible_meanings"],
                            supporting_examples_json=examples,
                            contradicting_examples_json=[],
                            alternative_interpretations_json=hint["benign_alternatives"],
                            review_status="pending",
                            confidence_score=0.5,
                        )
                    )

        db.flush()
        obs = (
            f"Identified {len(discovered)} contextual terminology candidate(s): {', '.join(discovered)}. "
            "Keywords or slang terms are never treated as proof of illicit activity; benign alternatives are included."
            if discovered
            else "No curated or recurring slang/code-switched terms flagged in current messages."
        )

        return AgentOutput(
            case_id=case_id,
            agent_name=self.agent_name,
            evidence_ids=list(dict.fromkeys(evidence_ids)),
            original_source_references=list(dict.fromkeys(source_refs)),
            observation=obs,
            supporting_evidence=supporting,
            exact_source_location=list(dict.fromkeys(source_refs)),
            confidence="low" if not discovered else "moderate",
            model_name=self.settings.llm_default_model,
            limitations=[
                "Terminology candidates require human examiner review to confirm domain meaning.",
                "Presence of a term does not establish intent or unlawful conduct.",
            ],
            alternative_explanations=[
                "Terms may reflect ordinary commerce, logistics, family conversation, or regional idioms."
            ],
        )
