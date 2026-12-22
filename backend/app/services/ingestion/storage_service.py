"""Immutable original evidence storage and safe archive handling."""

import mimetypes
import os
import shutil
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from app.core.config import get_settings
from app.services.integrity.hashing import CHUNK_SIZE, compute_sha256_file


@dataclass(frozen=True)
class StoredFileResult:
    """Result of storing an immutable original file."""

    original_filename: str
    relative_source_path: str
    stored_path: Path
    file_size_bytes: int
    sha256_hash: str
    mime_type: str | None


class ImmutableStorageService:
    """Manages write-once original evidence storage and separate derivatives/manifests."""

    def __init__(self) -> None:
        self.settings = get_settings()

    def get_originals_root(self, case_id: uuid.UUID, extraction_id: uuid.UUID) -> Path:
        root = self.settings.originals_dir / str(case_id) / str(extraction_id)
        root.mkdir(parents=True, exist_ok=True)
        return root

    def get_derivatives_root(self, case_id: uuid.UUID, extraction_id: uuid.UUID) -> Path:
        root = self.settings.derivatives_dir / str(case_id) / str(extraction_id)
        root.mkdir(parents=True, exist_ok=True)
        return root

    def store_original_stream(
        self,
        case_id: uuid.UUID,
        extraction_id: uuid.UUID,
        filename: str,
        stream: BinaryIO,
        relative_path: str | None = None,
    ) -> StoredFileResult:
        """Stream an uploaded file to immutable storage and compute its SHA-256 hash."""
        safe_name = Path(filename).name
        originals_root = self.get_originals_root(case_id, extraction_id)
        target_path = originals_root / safe_name

        # Avoid overwriting an existing immutable original
        if target_path.exists():
            stem = target_path.stem
            suffix = target_path.suffix
            target_path = originals_root / f"{stem}_{uuid.uuid4().hex[:8]}{suffix}"

        with target_path.open("wb") as out:
            while chunk := stream.read(CHUNK_SIZE):
                out.write(chunk)

        sha256_hex, size_bytes = compute_sha256_file(target_path)
        os.chmod(target_path, 0o444)

        mime_type, _ = mimetypes.guess_type(safe_name)
        return StoredFileResult(
            original_filename=safe_name,
            relative_source_path=relative_path or safe_name,
            stored_path=target_path,
            file_size_bytes=size_bytes,
            sha256_hash=sha256_hex,
            mime_type=mime_type,
        )

    def extract_archive_to_derivatives(
        self,
        archive_path: Path,
        case_id: uuid.UUID,
        extraction_id: uuid.UUID,
    ) -> list[StoredFileResult]:
        """Safely unpack a zip archive into derivatives/unpacked while guarding against ZipSlip."""
        dest_dir = self.get_derivatives_root(case_id, extraction_id) / "unpacked"
        dest_dir.mkdir(parents=True, exist_ok=True)
        extracted: list[StoredFileResult] = []

        with zipfile.ZipFile(archive_path, "r") as zf:
            for member in zf.infolist():
                if member.is_dir():
                    continue
                member_path = Path(member.filename)
                if member_path.is_absolute() or ".." in member_path.parts:
                    raise ValueError(f"Unsafe archive member path rejected: {member.filename}")

                target = (dest_dir / member_path).resolve()
                if not str(target).startswith(str(dest_dir.resolve())):
                    raise ValueError(f"Archive path traversal rejected: {member.filename}")

                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(member, "r") as src, target.open("wb") as dst:
                    shutil.copyfileobj(src, dst, length=CHUNK_SIZE)

                sha256_hex, size_bytes = compute_sha256_file(target)
                mime_type, _ = mimetypes.guess_type(target.name)
                extracted.append(
                    StoredFileResult(
                        original_filename=target.name,
                        relative_source_path=member.filename,
                        stored_path=target,
                        file_size_bytes=size_bytes,
                        sha256_hash=sha256_hex,
                        mime_type=mime_type,
                    )
                )

        return extracted
