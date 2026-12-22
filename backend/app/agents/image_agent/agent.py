"""Agent 4: Image and OCR Specialist Agent."""

import base64
import hashlib
import uuid
from pathlib import Path
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.artefacts import MediaAsset
from app.schemas.agents import AgentOutput
from app.services.ai.llm_gateway import LocalLLMGateway
from app.services.connections import check_ollama_connection


class ImageOCRAgent:
    """Processes images: metadata, OCR (PaddleOCR), near-duplicate hash, and visual observations."""

    agent_name = "image_ocr_agent"
    _cached_ocr = None

    def __init__(self) -> None:
        self.settings = get_settings()

    @classmethod
    def _get_ocr_engine(cls):
        if cls._cached_ocr is None:
            from paddleocr import PaddleOCR

            cls._cached_ocr = PaddleOCR(use_angle_cls=True, lang="en", show_log=False)
        return cls._cached_ocr

    def process_asset(
        self, db: Session, asset: MediaAsset, file_path: Optional[Path] = None
    ) -> AgentOutput:
        limitations: list[str] = []
        metadata = dict(asset.metadata_json or {})
        ocr_text: Optional[str] = None
        observations: list[str] = []

        if file_path and file_path.exists():
            # Image metadata via Pillow if installed
            try:
                from PIL import Image

                with Image.open(file_path) as img:
                    metadata["width"] = img.width
                    metadata["height"] = img.height
                    metadata["format"] = img.format
                    metadata["mode"] = img.mode
                    observations.append(f"Image dimensions: {img.width}x{img.height} ({img.format}).")
            except ImportError:
                limitations.append("Pillow not installed; image dimension extraction skipped.")
            except Exception as exc:
                limitations.append(f"Image metadata read error: {exc}")

            # OCR via PaddleOCR if installed
            try:
                ocr_engine = self._get_ocr_engine()
                result = ocr_engine.ocr(str(file_path), cls=True)
                lines = [
                    line[1][0]
                    for page in (result or [])
                    for line in (page or [])
                    if line and len(line) > 1
                ]
                ocr_text = "\n".join(lines) if lines else None
            except ImportError:
                limitations.append("PaddleOCR not installed; OCR skipped.")
            except Exception as exc:
                limitations.append(f"PaddleOCR error: {exc}")

            metadata["content_sha256"] = hashlib.sha256(file_path.read_bytes()).hexdigest()

            # Visual observation via local Vision LLM (Ollama) when reachable
            if check_ollama_connection().healthy:
                try:
                    img_b64 = base64.b64encode(file_path.read_bytes()).decode("ascii")
                    vlm_prompt = (
                        "Describe only directly visible objects, packaging, substances, scales, "
                        "currency, documents, or legible text in this image neutrally. "
                        "Do not assume guilt or intent; state any visual ambiguity."
                    )
                    vlm_resp = LocalLLMGateway().generate(
                        prompt=vlm_prompt,
                        model=self.settings.llm_vision_model,
                        images=[img_b64],
                        temperature=0.1,
                    )
                    if vlm_resp.text.strip():
                        observations.append(vlm_resp.text.strip())
                except Exception as exc:
                    limitations.append(f"Vision LLM analysis skipped: {exc}")
        else:
            limitations.append(
                f"Image binary not found on disk at '{asset.file_reference}'; only metadata inspected."
            )

        asset.ocr_text = ocr_text
        asset.visual_observations = " ".join(observations) if observations else None
        asset.metadata_json = metadata
        db.flush()

        return AgentOutput(
            case_id=asset.case_id,
            agent_name=self.agent_name,
            evidence_ids=[str(asset.evidence_record_id)],
            original_source_references=[asset.original_source_record_id],
            observation=asset.visual_observations or f"Inspected image record {asset.original_source_record_id}.",
            supporting_evidence=[
                {
                    "media_asset_id": str(asset.id),
                    "original_source_record_id": asset.original_source_record_id,
                    "ocr_text": ocr_text,
                    "metadata": metadata,
                }
            ],
            exact_source_location=[asset.file_reference or asset.original_source_record_id],
            confidence="moderate" if file_path and file_path.exists() else "low",
            model_name=self.settings.llm_vision_model,
            limitations=limitations or ["OCR output requires human verification for low-contrast text."],
            alternative_explanations=["Visual content or text may be cropped, edited, or out of context."],
        )

    def analyze_case(self, db: Session, case_id: uuid.UUID, base_dir: Optional[Path] = None) -> list[AgentOutput]:
        assets = db.scalars(
            select(MediaAsset).where(
                MediaAsset.case_id == case_id, MediaAsset.media_type == "image"
            )
        ).all()
        outputs: list[AgentOutput] = []
        for asset in assets:
            candidate: Optional[Path] = None
            if asset.file_reference:
                root = base_dir or (
                    self.settings.derivatives_dir
                    / str(asset.case_id)
                    / str(asset.extraction_id)
                    / "unpacked"
                )
                candidate = root / asset.file_reference
            outputs.append(self.process_asset(db, asset, candidate))
        return outputs
