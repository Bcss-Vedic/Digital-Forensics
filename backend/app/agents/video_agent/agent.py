"""Agent 6: Video Analysis Specialist Agent (OpenCV / FFmpeg + Audio forwarding)."""

import base64
import subprocess
import uuid
from pathlib import Path
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.audio_agent.agent import AudioAgent
from app.agents.media_filter import encode_image_for_vlm
from app.core.config import get_settings
from app.models.artefacts import MediaAsset, VideoFrame
from app.schemas.agents import AgentOutput
from app.services.ai.llm_gateway import LocalLLMGateway
from app.services.connections import check_ollama_connection


class VideoAgent:
    """Extracts video metadata, keyframes with timestamps, and forwards audio to AudioAgent."""

    agent_name = "video_agent"

    def __init__(self) -> None:
        self.settings = get_settings()
        self.audio_agent = AudioAgent()

    def process_asset(
        self, db: Session, asset: MediaAsset, file_path: Optional[Path] = None
    ) -> AgentOutput:
        limitations: list[str] = []
        frames_extracted = 0
        metadata = dict(asset.metadata_json or {})

        if file_path and file_path.exists():
            try:
                import cv2

                cap = cv2.VideoCapture(str(file_path))
                fps = cap.get(cv2.CAP_PROP_FPS) or 1.0
                frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
                metadata["fps"] = fps
                metadata["frame_count"] = frame_count
                metadata["duration_seconds"] = round(frame_count / fps, 2) if fps else 0.0

                out_dir = self.settings.thumbnails_dir / str(asset.case_id) / str(asset.id)
                out_dir.mkdir(parents=True, exist_ok=True)

                # Sample 1 frame every 5 seconds (up to 10 frames)
                ollama_up = check_ollama_connection().healthy
                gateway = LocalLLMGateway() if ollama_up else None
                step = max(1, int(fps * 5))
                idx = 0
                while idx < frame_count and frames_extracted < 10:
                    cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
                    ok, frame = cap.read()
                    if not ok:
                        break
                    frame_file = out_dir / f"frame_{frames_extracted:03d}.jpg"
                    cv2.imwrite(str(frame_file), frame)
                    frame_obs = "Extracted keyframe"
                    frame_ocr: Optional[str] = None
                    if gateway is not None:
                        try:
                            import json as _json

                            b64 = encode_image_for_vlm(frame_file, max_dim=1024)
                            vlm_resp = gateway.generate(
                                prompt=(
                                    'Return JSON with keys "ocr_text" (visible text or "") and '
                                    '"visual_description" (neutral description of visible objects/scene).'
                                ),
                                model=self.settings.llm_vision_model,
                                images=[b64],
                                temperature=0.1,
                                json_mode=True,
                            )
                            raw_text = vlm_resp.text.strip()
                            try:
                                parsed = _json.loads(raw_text)
                                frame_ocr = str(parsed.get("ocr_text") or "").strip() or None
                                frame_obs = str(parsed.get("visual_description") or "").strip() or frame_obs
                            except Exception:
                                if raw_text:
                                    frame_obs = raw_text
                        except Exception as exc:
                            limitations.append(f"Frame {idx} VLM skipped: {exc}")
                    db.add(
                        VideoFrame(
                            case_id=asset.case_id,
                            media_asset_id=asset.id,
                            frame_index=idx,
                            timestamp_seconds=round(idx / fps, 2),
                            frame_path=str(frame_file),
                            ocr_text=frame_ocr,
                            observation=frame_obs,
                        )
                    )
                    frames_extracted += 1
                    idx += step
                cap.release()
            except ImportError:
                limitations.append("OpenCV (cv2) not installed; keyframe extraction skipped.")
            except Exception as exc:
                limitations.append(f"Video frame extraction error: {exc}")

            # Extract audio track via ffmpeg if available and forward to AudioAgent
            audio_out = self.settings.derivatives_dir / str(asset.case_id) / f"{asset.id}.wav"
            audio_out.parent.mkdir(parents=True, exist_ok=True)
            try:
                subprocess.run(
                    ["ffmpeg", "-y", "-i", str(file_path), "-vn", "-acodec", "pcm_s16le", str(audio_out)],
                    check=True,
                    capture_output=True,
                )
                self.audio_agent.process_asset(db, asset, audio_out)
            except Exception:
                limitations.append("FFmpeg audio track extraction unavailable or no audio stream.")
        else:
            limitations.append(
                f"Video file not found on disk at '{asset.file_reference}'; only metadata inspected."
            )

        asset.metadata_json = metadata
        db.flush()
        limitations.append("Selected frame observations never prove the full content of a video.")

        return AgentOutput(
            case_id=asset.case_id,
            agent_name=self.agent_name,
            evidence_ids=[str(asset.evidence_record_id)],
            original_source_references=[asset.original_source_record_id],
            observation=f"Processed video {asset.original_source_record_id}; extracted {frames_extracted} frame(s).",
            supporting_evidence=[{"media_asset_id": str(asset.id), "frames_extracted": frames_extracted}],
            exact_source_location=[asset.file_reference or asset.original_source_record_id],
            confidence="moderate" if frames_extracted > 0 else "low",
            model_name=self.settings.llm_vision_model,
            limitations=limitations,
            alternative_explanations=["Uninspected segments between sampled frames may contain different context."],
        )

    def analyze_case(self, db: Session, case_id: uuid.UUID, base_dir: Optional[Path] = None) -> list[AgentOutput]:
        assets = db.scalars(
            select(MediaAsset).where(
                MediaAsset.case_id == case_id, MediaAsset.media_type == "video"
            )
        ).all()
        outputs: list[AgentOutput] = []
        for a in assets:
            if db.scalar(select(VideoFrame.id).where(VideoFrame.media_asset_id == a.id)):
                continue
            candidate: Optional[Path] = None
            if a.file_reference:
                root = base_dir or (
                    self.settings.derivatives_dir
                    / str(a.case_id)
                    / str(a.extraction_id)
                    / "unpacked"
                )
                candidate = root / a.file_reference
            outputs.append(self.process_asset(db, a, candidate))
        return outputs
