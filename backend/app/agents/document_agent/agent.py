"""Agent 7: Document Analysis Specialist Agent (PDF, DOCX, XLSX, TXT)."""

import uuid
from pathlib import Path
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.artefacts import Document, DocumentPage
from app.schemas.agents import AgentOutput


class DocumentAgent:
    """Extracts page-specific text and spreadsheet sheet/cell references from documents."""

    agent_name = "document_agent"

    def __init__(self) -> None:
        self.settings = get_settings()

    def process_document(
        self, db: Session, doc: Document, file_path: Optional[Path] = None
    ) -> AgentOutput:
        limitations: list[str] = []
        pages_extracted = 0
        ext = (doc.document_type or "").lower()

        if file_path and file_path.exists():
            if ext == "txt":
                text = file_path.read_text(encoding="utf-8", errors="replace")
                db.add(
                    DocumentPage(
                        case_id=doc.case_id,
                        document_id=doc.id,
                        page_number=1,
                        extracted_text=text,
                    )
                )
                pages_extracted = 1
            elif ext == "pdf":
                try:
                    from pypdf import PdfReader

                    reader = PdfReader(str(file_path))
                    for idx, page in enumerate(reader.pages, start=1):
                        db.add(
                            DocumentPage(
                                case_id=doc.case_id,
                                document_id=doc.id,
                                page_number=idx,
                                extracted_text=page.extract_text() or "",
                            )
                        )
                        pages_extracted += 1
                except ImportError:
                    limitations.append("pypdf not installed; PDF text extraction skipped.")
                except Exception as exc:
                    limitations.append(f"PDF extraction error: {exc}")
            elif ext == "docx":
                try:
                    import docx

                    d = docx.Document(str(file_path))
                    full_text = "\n".join(p.text for p in d.paragraphs if p.text.strip())
                    db.add(
                        DocumentPage(
                            case_id=doc.case_id,
                            document_id=doc.id,
                            page_number=1,
                            extracted_text=full_text,
                        )
                    )
                    pages_extracted = 1
                except ImportError:
                    limitations.append("python-docx not installed; DOCX extraction skipped.")
                except Exception as exc:
                    limitations.append(f"DOCX extraction error: {exc}")
            elif ext == "xlsx":
                try:
                    import openpyxl

                    wb = openpyxl.load_workbook(str(file_path), data_only=True, read_only=True)
                    for idx, sheet_name in enumerate(wb.sheetnames, start=1):
                        ws = wb[sheet_name]
                        rows = []
                        for r_idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
                            vals = [f"C{c_idx}:{v}" for c_idx, v in enumerate(row, start=1) if v is not None]
                            if vals:
                                rows.append(f"Row {r_idx}: " + ", ".join(vals))
                        db.add(
                            DocumentPage(
                                case_id=doc.case_id,
                                document_id=doc.id,
                                page_number=idx,
                                sheet_name=sheet_name,
                                extracted_text="\n".join(rows),
                            )
                        )
                        pages_extracted += 1
                    wb.close()
                except ImportError:
                    limitations.append("openpyxl not installed; XLSX extraction skipped.")
                except Exception as exc:
                    limitations.append(f"XLSX extraction error: {exc}")
            else:
                limitations.append(f"Unsupported document extension '{ext}'.")
        else:
            limitations.append(
                f"Document file not found on disk at '{doc.file_reference}'; only metadata catalogued."
            )

        doc.page_count = pages_extracted
        db.flush()

        return AgentOutput(
            case_id=doc.case_id,
            agent_name=self.agent_name,
            evidence_ids=[str(doc.evidence_record_id)],
            original_source_references=[doc.original_source_record_id],
            observation=f"Catalogued document '{doc.title or doc.original_source_record_id}' ({pages_extracted} page/sheet(s) extracted).",
            supporting_evidence=[
                {
                    "document_id": str(doc.id),
                    "original_source_record_id": doc.original_source_record_id,
                    "page_count": pages_extracted,
                }
            ],
            exact_source_location=[doc.file_reference or doc.original_source_record_id],
            confidence="high" if pages_extracted > 0 else "low",
            model_name=self.settings.llm_default_model,
            limitations=limitations or ["Document macros/scripts are never executed."],
            alternative_explanations=["Scanned PDFs without embedded text require OCR processing."],
        )

    def analyze_case(self, db: Session, case_id: uuid.UUID, base_dir: Optional[Path] = None) -> list[AgentOutput]:
        docs = db.scalars(select(Document).where(Document.case_id == case_id)).all()
        outputs: list[AgentOutput] = []
        for d in docs:
            if d.page_count > 0:
                continue
            candidate: Optional[Path] = None
            if d.file_reference:
                root = base_dir or (
                    self.settings.derivatives_dir
                    / str(d.case_id)
                    / str(d.extraction_id)
                    / "unpacked"
                )
                candidate = root / d.file_reference
            outputs.append(self.process_document(db, d, candidate))
        return outputs
