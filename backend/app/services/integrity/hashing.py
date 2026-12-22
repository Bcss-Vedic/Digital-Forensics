"""Streaming SHA-256 integrity hashing utilities."""

import hashlib
from pathlib import Path

CHUNK_SIZE = 1024 * 1024  # 1 MiB chunks for large forensic files


def compute_sha256_file(file_path: Path) -> tuple[str, int]:
    """Compute SHA-256 hex digest and byte size of a file using streaming reads."""
    hasher = hashlib.sha256()
    total_bytes = 0
    with file_path.open("rb") as handle:
        while chunk := handle.read(CHUNK_SIZE):
            hasher.update(chunk)
            total_bytes += len(chunk)
    return hasher.hexdigest(), total_bytes


def compute_sha256_bytes(data: bytes) -> str:
    """Compute SHA-256 hex digest of an in-memory byte buffer."""
    return hashlib.sha256(data).hexdigest()
