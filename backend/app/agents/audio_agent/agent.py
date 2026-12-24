# """Agent 5: Audio Transcription Specialist Agent (faster-whisper)."""

# import subprocess
# import uuid
# from pathlib import Path
# from typing import Optional

# import numpy as np

# from sqlalchemy import select
# from sqlalchemy.orm import Session

# from app.agents.media_filter import is_investigative_user_media
# from app.core.config import get_settings
# from app.models.artefacts import AudioTranscript, MediaAsset
# from app.schemas.agents import AgentOutput


# class AudioAgent:
#     """Transcribes audio files locally with faster-whisper and preserves segment timestamps."""

#     agent_name = "audio_agent"
#     _cached_model = None

#     def __init__(self) -> None:
#         self.settings = get_settings()

#     @classmethod
#     def _get_whisper_model(cls, force_cpu: bool = False):
#         if force_cpu or cls._cached_model is None:
#             from faster_whisper import WhisperModel

#             device = "cpu" if force_cpu else "auto"
#             cls._cached_model = WhisperModel("large-v3", device=device, compute_type="int8")
#         return cls._cached_model

#     def process_asset(
#         self, db: Session, asset: MediaAsset, file_path: Optional[Path] = None
#     ) -> AgentOutput:
#         limitations: list[str] = []
#         transcript_text: Optional[str] = None
#         detected_lang: Optional[str] = None
#         segments_data: list[dict] = []

#         if file_path and file_path.exists():
#             try:
#                 model = self._get_whisper_model()
#                 audio_input: object = str(file_path)
#                 try:
#                     proc = subprocess.run(
#                         [
#                             "ffmpeg",
#                             "-nostdin",
#                             "-threads",
#                             "0",
#                             "-i",
#                             str(file_path),
#                             "-f",
#                             "f32le",
#                             "-acodec",
#                             "pcm_f32le",
#                             "-ac",
#                             "1",
#                             "-ar",
#                             "16000",
#                             "pipe:1",
#                         ],
#                         capture_output=True,
#                         check=True,
#                     )
#                     audio_input = np.frombuffer(proc.stdout, np.float32)
#                 except Exception:
#                     pass
#                 try:
#                     segments, info = model.transcribe(audio_input)
#                 except RuntimeError as rt_exc:
#                     if "libcublas" in str(rt_exc).lower() or "cuda" in str(rt_exc).lower():
#                         model = self._get_whisper_model(force_cpu=True)
#                         segments, info = model.transcribe(audio_input)
#                     else:
#                         raise
#                 detected_lang = getattr(info, "language", None)
#                 text_parts: list[str] = []
#                 for seg in segments:
#                     segments_data.append(
#                         {
#                             "start": round(seg.start, 2),
#                             "end": round(seg.end, 2),
#                             "text": seg.text.strip(),
#                             "avg_logprob": getattr(seg, "avg_logprob", None),
#                         }
#                     )
#                     text_parts.append(seg.text.strip())
#                 transcript_text = " ".join(text_parts)
#             except ImportError:
#                 limitations.append("faster-whisper not installed; speech-to-text skipped.")
#             except Exception as exc:
#                 limitations.append(f"Audio transcription error: {exc}")
#         else:
#             limitations.append(
#                 f"Audio file not found on disk at '{asset.file_reference}'; transcription skipped."
#             )

#         if transcript_text is not None:
#             db.add(
#                 AudioTranscript(
#                     case_id=asset.case_id,
#                     media_asset_id=asset.id,
#                     language=detected_lang,
#                     full_text=transcript_text,
#                     segments_json=segments_data,
#                     model_name="faster-whisper-base",
#                 )
#             )
#             db.flush()

#         limitations.append(
#             "Automated speech-to-text may contain recognition errors; never treat uncertain speech as verified."
#         )

#         return AgentOutput(
#             case_id=asset.case_id,
#             agent_name=self.agent_name,
#             evidence_ids=[str(asset.evidence_record_id)],
#             original_source_references=[asset.original_source_record_id],
#             observation=(
#                 f"Transcribed audio {asset.original_source_record_id} (language: {detected_lang or 'unknown'})."
#                 if transcript_text
#                 else f"Audio asset {asset.original_source_record_id} catalogued without transcript."
#             ),
#             supporting_evidence=[
#                 {
#                     "media_asset_id": str(asset.id),
#                     "language": detected_lang,
#                     "segments_count": len(segments_data),
#                 }
#             ],
#             exact_source_location=[asset.file_reference or asset.original_source_record_id],
#             confidence="moderate" if transcript_text else "low",
#             model_name="faster-whisper-base",
#             limitations=limitations,
#             alternative_explanations=["Background noise or overlapping speakers may alter transcription."],
#         )

#     def analyze_case(self, db: Session, case_id: uuid.UUID, base_dir: Optional[Path] = None) -> list[AgentOutput]:
#         assets = db.scalars(
#             select(MediaAsset).where(
#                 MediaAsset.case_id == case_id, MediaAsset.media_type == "audio"
#             )
#         ).all()
#         outputs: list[AgentOutput] = []
#         for idx, a in enumerate(assets, start=1):
#             if not is_investigative_user_media(a.file_reference):
#                 continue
#             if db.scalar(select(AudioTranscript.id).where(AudioTranscript.media_asset_id == a.id)):
#                 continue
#             candidate: Optional[Path] = None
#             if a.file_reference:
#                 root = base_dir or (
#                     self.settings.derivatives_dir
#                     / str(a.case_id)
#                     / str(a.extraction_id)
#                     / "unpacked"
#                 )
#                 candidate = root / a.file_reference
#             outputs.append(self.process_asset(db, a, candidate))
#             if idx % 25 == 0:
#                 db.commit()
#         return outputs


################## OLD which is working fine #################

"""Agent 5: Audio Transcription Specialist Agent (faster-whisper)."""

import subprocess
import uuid
from pathlib import Path
from typing import Optional

import numpy as np

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.media_filter import is_investigative_user_media
from app.core.config import get_settings
from app.models.artefacts import AudioTranscript, MediaAsset
from app.schemas.agents import AgentOutput


class AudioAgent:
    """Transcribes audio files locally with faster-whisper and preserves segment timestamps."""

    agent_name = "audio_agent"
    _cached_model = None

    def __init__(self) -> None:
        self.settings = get_settings()

    @classmethod
    def _get_whisper_model(cls):
        if cls._cached_model is None:
            from faster_whisper import WhisperModel

            cls._cached_model = WhisperModel("large-v3", device="auto", compute_type="int8")
        return cls._cached_model

    def process_asset(
        self, db: Session, asset: MediaAsset, file_path: Optional[Path] = None
    ) -> AgentOutput:
        limitations: list[str] = []
        transcript_text: Optional[str] = None
        detected_lang: Optional[str] = None
        segments_data: list[dict] = []

        if file_path and file_path.exists():
            try:
                model = self._get_whisper_model()
                audio_input: object = str(file_path)
                try:
                    proc = subprocess.run(
                        [
                            "ffmpeg",
                            "-nostdin",
                            "-threads",
                            "0",
                            "-i",
                            str(file_path),
                            "-f",
                            "f32le",
                            "-acodec",
                            "pcm_f32le",
                            "-ac",
                            "1",
                            "-ar",
                            "16000",
                            "pipe:1",
                        ],
                        capture_output=True,
                        check=True,
                    )
                    audio_input = np.frombuffer(proc.stdout, np.float32)
                except Exception:
                    pass
                segments, info = model.transcribe(audio_input)
                detected_lang = getattr(info, "language", None)
                text_parts: list[str] = []
                for seg in segments:
                    segments_data.append(
                        {
                            "start": round(seg.start, 2),
                            "end": round(seg.end, 2),
                            "text": seg.text.strip(),
                            "avg_logprob": getattr(seg, "avg_logprob", None),
                        }
                    )
                    text_parts.append(seg.text.strip())
                transcript_text = " ".join(text_parts)
            except ImportError:
                limitations.append("faster-whisper not installed; speech-to-text skipped.")
            except Exception as exc:
                limitations.append(f"Audio transcription error: {exc}")
        else:
            limitations.append(
                f"Audio file not found on disk at '{asset.file_reference}'; transcription skipped."
            )

        if transcript_text is not None:
            db.add(
                AudioTranscript(
                    case_id=asset.case_id,
                    media_asset_id=asset.id,
                    language=detected_lang,
                    full_text=transcript_text,
                    segments_json=segments_data,
                    model_name="faster-whisper-base",
                )
            )
            db.flush()

        limitations.append(
            "Automated speech-to-text may contain recognition errors; never treat uncertain speech as verified."
        )

        return AgentOutput(
            case_id=asset.case_id,
            agent_name=self.agent_name,
            evidence_ids=[str(asset.evidence_record_id)],
            original_source_references=[asset.original_source_record_id],
            observation=(
                f"Transcribed audio {asset.original_source_record_id} (language: {detected_lang or 'unknown'})."
                if transcript_text
                else f"Audio asset {asset.original_source_record_id} catalogued without transcript."
            ),
            supporting_evidence=[
                {
                    "media_asset_id": str(asset.id),
                    "language": detected_lang,
                    "segments_count": len(segments_data),
                }
            ],
            exact_source_location=[asset.file_reference or asset.original_source_record_id],
            confidence="moderate" if transcript_text else "low",
            model_name="faster-whisper-base",
            limitations=limitations,
            alternative_explanations=["Background noise or overlapping speakers may alter transcription."],
        )

    def analyze_case(self, db: Session, case_id: uuid.UUID, base_dir: Optional[Path] = None) -> list[AgentOutput]:
        assets = db.scalars(
            select(MediaAsset).where(
                MediaAsset.case_id == case_id, MediaAsset.media_type == "audio"
            )
        ).all()
        outputs: list[AgentOutput] = []
        for idx, a in enumerate(assets, start=1):
            if not is_investigative_user_media(a.file_reference):
                continue
            if db.scalar(select(AudioTranscript.id).where(AudioTranscript.media_asset_id == a.id)):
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
            if idx % 25 == 0:
                db.commit()
        return outputs
