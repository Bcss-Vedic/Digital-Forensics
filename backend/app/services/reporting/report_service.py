"""Structured forensic investigation report generation service."""

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.case import Case, Extraction
from app.models.investigation import Finding, TerminologyCandidate
from app.models.job import AuditLog


class ReportGenerationService:
    """Generates traceable draft investigation reports in Markdown and JSON (and DOCX if installed)."""

    def __init__(self) -> None:
        self.settings = get_settings()

    def generate_case_report(
        self,
        db: Session,
        case_id: uuid.UUID,
        include_pending: bool = True,
        output_format: str = "markdown",
    ) -> dict:
        case = db.get(Case, case_id)
        if not case:
            raise ValueError(f"Case {case_id} not found")

        extractions = db.scalars(
            select(Extraction).where(Extraction.case_id == case_id)
        ).all()
        findings = db.scalars(
            select(Finding)
            .where(Finding.case_id == case_id)
            .order_by(Finding.created_at.asc())
        ).all()
        if not include_pending:
            findings = [f for f in findings if f.examiner_decision != "pending"]

        terms = db.scalars(
            select(TerminologyCandidate).where(TerminologyCandidate.case_id == case_id)
        ).all()

        report_id = f"report-{uuid.uuid4().hex[:10]}"
        out_dir = self.settings.reports_dir / str(case_id)
        out_dir.mkdir(parents=True, exist_ok=True)
        generated_at = datetime.now(timezone.utc).isoformat()

        md_lines = [
            f"# Digital Forensics Investigation Report — {case.case_number}",
            f"**Title**: {case.title}",
            f"**Generated At (UTC)**: {generated_at}",
            f"**Report ID**: `{report_id}`",
            "",
            "> **Forensic Notice**: AI-generated observations remain draft observations until reviewed and accepted by an authorized examiner. This system never determines guilt.",
            "",
            "## 1. Extractions Reviewed",
        ]
        for ext in extractions:
            md_lines.append(
                f"- **{ext.extraction_name}** (`{ext.id}`) — Format: `{ext.source_format}`, Adapter: `{ext.parser_adapter}` (`{ext.parser_version}`), Status: `{ext.status}`"
            )

        md_lines.append("")
        md_lines.append(f"## 2. Findings ({len(findings)})")
        for idx, f in enumerate(findings, start=1):
            md_lines.extend(
                [
                    f"### Finding {idx}: {f.investigation_question}",
                    f"- **Finding ID**: `{f.id}`",
                    f"- **Examiner Decision**: `{f.examiner_decision}` | **Validation**: `{f.validation_status}`",
                    f"- **Agent / Model**: `{f.agent_name}` / `{f.model_name}` (`{f.processing_run_id}`)",
                    f"- **Neutral Observation**: {f.neutral_observation}",
                    f"- **Exact Source References**: {', '.join(f.exact_source_references_json) or 'None'}",
                    f"- **Alternative Explanations**: {'; '.join(f.alternative_explanations_json) or 'None'}",
                    f"- **Limitations**: {f.limitations}",
                    f"- **Examiner Notes**: {f.examiner_notes or 'None'}",
                    "",
                ]
            )

        md_lines.append(f"## 3. Contextual Terminology Candidates ({len(terms)})")
        for t in terms:
            md_lines.append(
                f"- **{t.term}** ({t.language or 'unknown'}, freq={t.frequency}, status=`{t.review_status}`): "
                f"Meanings={t.possible_meanings_json} | Benign alternatives={t.alternative_interpretations_json}"
            )

        markdown_content = "\n".join(md_lines)
        md_path = out_dir / f"{report_id}.md"
        md_path.write_text(markdown_content, encoding="utf-8")

        json_path = out_dir / f"{report_id}.json"
        json_payload = {
            "report_id": report_id,
            "case_id": str(case.id),
            "case_number": case.case_number,
            "generated_at_utc": generated_at,
            "findings_count": len(findings),
            "markdown_path": str(md_path),
            "markdown_content": markdown_content,
        }
        json_path.write_text(json.dumps(json_payload, indent=2), encoding="utf-8")

        docx_path: Path | None = None
        if output_format == "docx":
            try:
                import docx

                doc = docx.Document()
                for line in md_lines:
                    doc.add_paragraph(line)
                docx_path = out_dir / f"{report_id}.docx"
                doc.save(str(docx_path))
            except ImportError:
                docx_path = None

        db.add(
            AuditLog(
                case_id=case.id,
                action="report_generated",
                resource_type="report",
                resource_id=report_id,
                details_json={"md_path": str(md_path), "findings_count": len(findings)},
            )
        )
        db.commit()

        return {
            "report_id": report_id,
            "case_id": str(case.id),
            "findings_count": len(findings),
            "markdown_path": str(md_path),
            "docx_path": str(docx_path) if docx_path else None,
            "markdown_content": markdown_content,
        }
