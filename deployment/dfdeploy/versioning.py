"""Source snapshot and release identifier generation."""

from __future__ import annotations

import hashlib
import posixpath
import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from fnmatch import fnmatchcase
from pathlib import Path

from .config import ReleaseConfig
from .errors import BuildError, ConfigError
from .package import MODEL_SUFFIXES

# Build inputs follow the protected-release snapshot (release-candidate/build/snapshot.py).
INCLUDE_DIRS = ["backend/app", "backend/migrations", "frontend/src", "frontend/public"]
INCLUDE_GLOBS = ["frontend/tsconfig*.json"]
INCLUDE_FILES = [
    "backend/alembic.ini",
    "backend/requirements.txt",
    "backend/requirements-worker.txt",
    "frontend/index.html",
    "frontend/package.json",
    "frontend/package-lock.json",
    "frontend/vite.config.ts",
    "deploy/serve_frontend.py",
]
MAX_INPUT_BYTES = 20 * 1024 * 1024
_SKIP_DIRS = {"__pycache__", "node_modules", ".git", ".pytest_cache"}
COMMIT_RE = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


@dataclass
class Snapshot:
    """Normalized build inputs and their combined digest."""

    files: dict[str, bytes]
    sha256: str


def is_build_input(rel: str) -> bool:
    """Return whether a repository path is an input of the build."""
    globbed = rel.count("/") == 1 and any(fnmatchcase(rel, g) for g in INCLUDE_GLOBS)
    if rel in INCLUDE_FILES or globbed:
        return True
    if not any(rel.startswith(d + "/") for d in INCLUDE_DIRS):
        return False
    return not _SKIP_DIRS & set(rel.split("/")) and not rel.endswith((".pyc", ".pyo"))


def collect_sources(repo: Path, tracked: Iterable[str]) -> Snapshot:
    """Read the build inputs, refusing secrets, model weights and links."""
    repo = Path(repo)
    files = {}
    for rel in sorted(r for r in tracked if is_build_input(r)):
        p = repo / rel
        name, suffix = posixpath.basename(rel), posixpath.splitext(rel)[1]
        if p.is_symlink():
            raise BuildError(f"Symlinks are not allowed in build inputs: {rel}")
        if suffix.lower() in MODEL_SUFFIXES:
            raise BuildError(
                f"Model weights must not be part of the build inputs: {rel}.",
                "Remove them from the repository. Models are installed on the servers separately.",
            )
        if name.startswith(".env") or suffix in (".env", ".pem", ".key"):
            raise BuildError(f"Refusing to include possible secret file: {rel}")
        if p.stat().st_size > MAX_INPUT_BYTES:
            raise BuildError(f"Build input is unexpectedly large: {rel}")
        data = p.read_bytes()
        files[rel] = data if b"\0" in data else data.replace(b"\r\n", b"\n")
    manifest = "".join(f"{hashlib.sha256(d).hexdigest()}  {r}\n" for r, d in files.items())
    return Snapshot(files, hashlib.sha256(manifest.encode()).hexdigest())


def write_snapshot(snap: Snapshot, dest: Path) -> None:
    """Materialize a snapshot in ``dest``."""
    for rel, data in snap.files.items():
        out = dest / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)


@dataclass
class Release:
    """Identity of one release. ``release_id`` is shared by all components of a commit."""

    release_id: str
    app_version: str
    release_type: str
    git_commit: str
    git_branch: str
    snapshot_sha256: str
    epoch: int
    prefix: str = ""
    local: bool = False

    def worker_id(self, worker_prefix: str) -> str:
        """Return the same identifier with the worker prefix."""
        return worker_prefix + self.release_id[len(self.prefix) :]

    @property
    def channel(self) -> str:
        """Return the release channel recorded in RELEASE.json."""
        t = self.release_type.lower()
        if t.startswith("rc"):
            return "release-candidate"
        return t or "stable"

    def to_dict(self) -> dict:
        """Return the serializable form."""
        return asdict(self)


_ID_RE = re.compile(
    r"^(?P<ver>\d+\.\d+\.\d+(?:[.][0-9A-Za-z.]+)?)(?:-(?P<type>[A-Za-z][0-9A-Za-z.]*))?$"
)


def detect_app_version(snap: Snapshot) -> str:
    """Read the version from the backend settings or frontend/package.json."""
    text = snap.files.get("backend/app/core/config.py", b"").decode("utf-8", "replace")
    m = re.search(r"app_version\s*:\s*str\s*=\s*[\"']([^\"']+)[\"']", text)
    if m:
        return m.group(1)
    text = snap.files.get("frontend/package.json", b"").decode("utf-8", "replace")
    m = re.search(r"\"version\"\s*:\s*\"([^\"]+)\"", text)
    if m:
        return m.group(1)
    raise ConfigError(
        "Cannot detect the application version.", "Set release.version or pass --version."
    )


def parse_version(value: str, prefix: str) -> tuple[str, str]:
    """Split a version such as '0.1.0-rc2' into version and release type."""
    body = value[len(prefix) + 1 :] if value.startswith(prefix + "-") else value
    body = body[1:] if re.match(r"v\d", body) else body
    m = _ID_RE.match(body)
    if not m:
        raise ConfigError(
            f"Invalid version '{value}'.",
            f"Use a version such as '0.1.0' or '{prefix}-0.1.0-rc2' in --version or "
            "release.version.",
        )
    return m.group("ver"), m.group("type") or ""


def make_release(
    snap: Snapshot,
    cfg: ReleaseConfig,
    override: str | None,
    *,
    commit: str,
    branch: str,
    epoch: int,
    local_digest: str = "",
) -> Release:
    """Derive the release identifier from configuration and the source commit."""
    if not COMMIT_RE.fullmatch(commit):
        raise BuildError(f"A full Git commit is required to name a release, got '{commit}'.")
    version = override or cfg.version
    if not version or version == "auto":
        app_version, rtype = detect_app_version(snap), cfg.release_type
    else:
        app_version, rtype = parse_version(version, cfg.prefix)
        rtype = rtype or ("" if override else cfg.release_type)
    if rtype and not re.fullmatch(r"[A-Za-z][0-9A-Za-z.]*", rtype):
        raise ConfigError(f"Invalid release type '{rtype}'.", "Correct release.release_type.")
    if not re.fullmatch(r"\d+\.\d+\.\d+([.][0-9A-Za-z.]+)?", app_version):
        raise ConfigError(f"Invalid application version '{app_version}'")
    parts = [cfg.prefix, app_version, rtype, commit[: cfg.hash_length]]
    if local_digest:
        parts.append(local_digest[: cfg.hash_length])
    rid = "-".join(p for p in parts if p)
    return Release(
        rid, app_version, rtype, commit, branch, snap.sha256, epoch, cfg.prefix, bool(local_digest)
    )
