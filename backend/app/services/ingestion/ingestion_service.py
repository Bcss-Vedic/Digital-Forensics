"""Evidence ingestion, manifest generation, inventory, and resumable processing."""

import json
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.models.case import Device, Extraction
from app.models.evidence import EvidenceFile, EvidenceRecord
from app.models.job import AuditLog, ProcessingJob
from app.schemas.extraction import InventoryBreakdown
from app.services.ingestion.storage_service import ImmutableStorageService
from app.services.normalization.artefact_normalizer import ArtefactNormalizer
from app.services.parsing.registry import ParserAdapterRegistry
from app.services.search.indexing_service import CaseIndexingService

logger = get_logger(__name__)


class IngestionService:
    """Handles evidence upload preservation, manifest creation, parsing, and inventory."""

    def __init__(self) -> None:
        self.settings = get_settings()
        self.storage = ImmutableStorageService()
        self.registry = ParserAdapterRegistry()
        self.normalizer = ArtefactNormalizer()

    def ingest_files(
        self,
        db: Session,
        case_id: uuid.UUID,
        extraction_name: str,
        files: list[tuple[str, BinaryIO]],
    ) -> tuple[Extraction, ProcessingJob]:
        """Store original files immutably, generate import manifest, and queue processing job."""
        extraction = Extraction(
            case_id=case_id,
            extraction_name=extraction_name,
            source_format="pending_detection",
            status="uploaded",
        )
        db.add(extraction)
        db.flush()

        manifest_files: list[dict] = []
        for filename, stream in files:
            stored = self.storage.store_original_stream(
                case_id=case_id,
                extraction_id=extraction.id,
                filename=filename,
                stream=stream,
            )
            ev_file = EvidenceFile(
                case_id=case_id,
                extraction_id=extraction.id,
                original_filename=stored.original_filename,
                relative_source_path=stored.relative_source_path,
                stored_path=str(stored.stored_path),
                storage_tier="original",
                mime_type=stored.mime_type,
                file_size_bytes=stored.file_size_bytes,
                sha256_hash=stored.sha256_hash,
                is_corrupt=False,
            )
            db.add(ev_file)
            manifest_files.append(
                {
                    "original_filename": stored.original_filename,
                    "stored_path": str(stored.stored_path),
                    "file_size_bytes": stored.file_size_bytes,
                    "sha256_hash": stored.sha256_hash,
                    "mime_type": stored.mime_type,
                }
            )

        self.settings.manifests_dir.mkdir(parents=True, exist_ok=True)
        manifest_path = self.settings.manifests_dir / f"{extraction.id}.json"
        manifest_payload = {
            "manifest_version": "1.0",
            "case_id": str(case_id),
            "extraction_id": str(extraction.id),
            "extraction_name": extraction_name,
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "files": manifest_files,
        }
        manifest_path.write_text(json.dumps(manifest_payload, indent=2), encoding="utf-8")

        extraction.manifest_path = str(manifest_path)

        job = ProcessingJob(
            case_id=case_id,
            extraction_id=extraction.id,
            job_type="extraction_ingest",
            status="queued",
            total_items=len(manifest_files),
            processed_items=0,
            failed_items=0,
            checkpoint_json={"stage": "uploaded"},
        )
        db.add(job)
        db.add(
            AuditLog(
                case_id=case_id,
                action="extraction_uploaded",
                resource_type="extraction",
                resource_id=str(extraction.id),
                details_json={"file_count": len(manifest_files), "manifest": str(manifest_path)},
            )
        )
        db.commit()
        db.refresh(extraction)
        db.refresh(job)
        return extraction, job

    def process_extraction(self, db: Session, extraction_id: uuid.UUID, job_id: uuid.UUID | None = None) -> ProcessingJob:
        """Parse an uploaded extraction into normalized EvidenceRecord rows (idempotent & resumable)."""
        extraction = db.get(Extraction, extraction_id)
        if not extraction:
            raise ValueError(f"Extraction {extraction_id} not found")

        job = db.get(ProcessingJob, job_id) if job_id else None
        if job is None:
            job = ProcessingJob(
                case_id=extraction.case_id,
                extraction_id=extraction.id,
                job_type="extraction_parse",
                status="running",
            )
            db.add(job)
            db.flush()
        else:
            job.status = "running"

        extraction.status = "processing"
        db.commit()

        try:
            originals_root = self.storage.get_originals_root(extraction.case_id, extraction.id)
            parse_root = originals_root

            # If a zip archive was uploaded, unpack it safely into derivatives/unpacked (skip if already unpacked)
            zip_files = list(originals_root.glob("*.zip"))
            if zip_files:
                unpacked_dir = self.storage.get_derivatives_root(extraction.case_id, extraction.id) / "unpacked"
                if not (unpacked_dir.exists() and any(unpacked_dir.iterdir())):
                    for zf_path in zip_files:
                        unpacked = self.storage.extract_archive_to_derivatives(
                            zf_path, extraction.case_id, extraction.id
                        )
                        for item in unpacked:
                            existing_file = db.scalar(
                                select(EvidenceFile).where(
                                    EvidenceFile.extraction_id == extraction.id,
                                    EvidenceFile.sha256_hash == item.sha256_hash,
                                    EvidenceFile.relative_source_path == item.relative_source_path,
                                )
                            )
                            if not existing_file:
                                db.add(
                                    EvidenceFile(
                                        case_id=extraction.case_id,
                                        extraction_id=extraction.id,
                                        original_filename=item.original_filename,
                                        relative_source_path=item.relative_source_path,
                                        stored_path=str(item.stored_path),
                                        storage_tier="derivative_unpacked",
                                        mime_type=item.mime_type,
                                        file_size_bytes=item.file_size_bytes,
                                        sha256_hash=item.sha256_hash,
                                    )
                                )
                parse_root = unpacked_dir

            adapter = self.registry.resolve(parse_root)
            if adapter is None:
                extraction.source_format = "unsupported"
                extraction.status = "unsupported_format"
                job.status = "completed_with_warnings"
                job.error_message = "No registered parser adapter matched the uploaded export format."
                job.checkpoint_json = {"stage": "adapter_not_found", "parse_root": str(parse_root)}
                db.commit()
                db.refresh(job)
                return job

            parsed = adapter.parse(parse_root)
            extraction.source_format = parsed.source_format
            extraction.parser_adapter = parsed.adapter_name
            extraction.parser_version = parsed.parser_version

            device_id = extraction.device_id
            if parsed.device and not device_id:
                device = Device(
                    case_id=extraction.case_id,
                    device_label=parsed.device.device_label,
                    manufacturer=parsed.device.manufacturer,
                    model=parsed.device.model,
                    os_name=parsed.device.os_name,
                    os_version=parsed.device.os_version,
                    imei=parsed.device.imei,
                    serial_number=parsed.device.serial_number,
                    metadata_json=parsed.device.metadata,
                )
                db.add(device)
                db.flush()
                device_id = device.id
                extraction.device_id = device_id

            existing_ids = set(
                db.scalars(
                    select(EvidenceRecord.original_source_record_id).where(
                        EvidenceRecord.extraction_id == extraction.id
                    )
                ).all()
            )

            job.total_items = len(parsed.records)
            processed = 0
            failed = 0

            for rec in parsed.records:
                if rec.original_source_record_id in existing_ids:
                    processed += 1
                    continue

                status = "processed" if rec.processing_status == "pending" else rec.processing_status
                if status == "failed":
                    failed += 1
                else:
                    processed += 1

                history = [
                    {
                        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                        "adapter": parsed.adapter_name,
                        "parser_version": parsed.parser_version,
                        "status": status,
                        "detail": rec.error_detail,
                    }
                ]

                db.add(
                    EvidenceRecord(
                        case_id=extraction.case_id,
                        extraction_id=extraction.id,
                        device_id=device_id,
                        source_application=rec.source_application,
                        original_source_record_id=rec.original_source_record_id,
                        original_file_reference=rec.original_file_reference,
                        evidence_type=rec.evidence_type,
                        original_timestamp_raw=rec.original_timestamp_raw,
                        normalized_timestamp_utc=rec.normalized_timestamp_utc,
                        source_timezone=rec.source_timezone,
                        attachment_references_json=rec.attachment_references,
                        sha256_hash=rec.sha256_hash,
                        parser_version=parsed.parser_version,
                        processing_status=status,
                        processing_history_json=history,
                        raw_metadata_json=rec.raw_metadata,
                    )
                )

            db.flush()
            norm_counts = self.normalizer.normalize_extraction_records(db, extraction.id)
            index_stats = CaseIndexingService().index_case(db, extraction.case_id)

            job.processed_items = processed
            job.failed_items = failed
            job.status = "completed"
            job.checkpoint_json = {
                "stage": "normalized",
                "adapter": parsed.adapter_name,
                "warnings": parsed.warnings,
                "normalized": norm_counts,
                "vector_indexed": index_stats,
            }
            extraction.status = "completed"
            extraction.summary_stats_json = {
                "total_records": len(parsed.records),
                "processed_or_unsupported": processed,
                "failed": failed,
                "warnings": parsed.warnings,
                "normalized": norm_counts,
            }
            db.add(
                AuditLog(
                    case_id=extraction.case_id,
                    action="extraction_processed",
                    resource_type="extraction",
                    resource_id=str(extraction.id),
                    details_json=extraction.summary_stats_json,
                )
            )
            db.commit()
            db.refresh(job)
            return job

        except Exception as exc:
            logger.exception("extraction_processing_failed", extraction_id=str(extraction_id))
            extraction.status = "failed"
            job.status = "failed"
            job.error_message = str(exc)
            db.commit()
            db.refresh(job)
            return job

    def get_inventory(self, db: Session, extraction_id: uuid.UUID) -> InventoryBreakdown:
        """Return full artefact inventory for an extraction including unsupported/failed records."""
        extraction = db.get(Extraction, extraction_id)
        if not extraction:
            raise ValueError(f"Extraction {extraction_id} not found")

        files = db.scalars(
            select(EvidenceFile).where(EvidenceFile.extraction_id == extraction_id)
        ).all()
        records = db.scalars(
            select(EvidenceRecord).where(EvidenceRecord.extraction_id == extraction_id)
        ).all()

        status_counts = Counter(r.processing_status for r in records)
        type_counts = Counter(r.evidence_type for r in records)

        unsupported = [
            {
                "id": str(r.id),
                "original_source_record_id": r.original_source_record_id,
                "evidence_type": r.evidence_type,
                "source_application": r.source_application,
                "raw_metadata": r.raw_metadata_json,
            }
            for r in records
            if r.processing_status == "unsupported"
        ]
        failed = [
            {
                "id": str(r.id),
                "original_source_record_id": r.original_source_record_id,
                "evidence_type": r.evidence_type,
                "processing_history": r.processing_history_json,
            }
            for r in records
            if r.processing_status == "failed"
        ]

        return InventoryBreakdown(
            extraction_id=extraction.id,
            case_id=extraction.case_id,
            status=extraction.status,
            source_format=extraction.source_format,
            parser_adapter=extraction.parser_adapter,
            parser_version=extraction.parser_version,
            total_files=len(files),
            corrupt_files=sum(1 for f in files if f.is_corrupt),
            total_records=len(records),
            status_counts=dict(status_counts),
            type_counts=dict(type_counts),
            unsupported_records=unsupported,
            failed_records=failed,
        )
