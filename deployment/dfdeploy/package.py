"""Package validation, manifests and deterministic archives.

Standard library only and free of relative imports: this module also runs inside the Linux build environment.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import posixpath
import re
import tarfile
import zipfile
from pathlib import Path

SO_NAME = "app.cpython-312-x86_64-linux-gnu.so"
EXECUTABLES = {"bin/run-worker.sh"}

# Rules carried over from release-candidate/build/validate_package.py.
ALLOWED_PY = {"frontend/serve_frontend.py"}
BAD_SUFFIX = {
    ".pyc",
    ".pyo",
    ".pyi",
    ".ts",
    ".tsx",
    ".jsx",
    ".map",
    ".c",
    ".h",
    ".o",
    ".os",
    ".const",
    ".mako",
    ".pem",
    ".key",
    ".env",
    ".toml",
}
# AI model weights are installed on the servers independently and never shipped.
MODEL_SUFFIXES = {
    ".safetensors", ".bin", ".onnx", ".pt", ".pth", ".ckpt", ".gguf", ".ggml", ".h5", ".hdf5",
    ".tflite", ".keras", ".pb", ".msgpack", ".mlmodel", ".nemo", ".pte", ".engine", ".npz",
}  # fmt: skip
BAD_SUFFIX |= MODEL_SUFFIXES
MODEL_MAGIC = (b"GGUF", b"lmgg", b"GGML")
BAD_PARTS = {".git", "__pycache__", "node_modules", "src", "tests", "migrations", ".ssh", ".venv"}
SECRET = re.compile(
    rb"(BEGIN [A-Z ]*PRIVATE KEY|change-me-|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{30,}"
    rb"|postgres(ql)?(\+\w+)?://[^:/\s]+:[^@/\s]+@)"
)
MAX_FILE = 200 * 1024 * 1024

REQUIRED = {
    "backend": [
        "RELEASE.json",
        f"backend/{SO_NAME}",
        "backend/MIGRATIONS.json",
        "backend/requirements.lock",
    ],
    "frontend": ["RELEASE.json", "frontend/serve_frontend.py", "frontend/dist/index.html"],
    "worker": [
        "RELEASE.json",
        "MODULES.txt",
        "requirements.lock",
        f"worker/{SO_NAME}",
        "bin/run-worker.sh",
        "deploy/INSTALL.md",
    ],
}
ROOTS = {"backend": "backend/", "frontend": "frontend/", "worker": None}


class InvalidPackageError(Exception):
    """A package breaks a validation rule."""


def sha256_file(path: Path | str) -> str:
    """Return the SHA-256 of a file."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def list_files(root: Path) -> list[str]:
    """Sorted relative POSIX paths of all files below ``root``."""
    return sorted(p.relative_to(root).as_posix() for p in Path(root).rglob("*") if p.is_file())


def write_manifest(root: Path) -> None:
    """Write MANIFEST.sha256 for every other file."""
    root = Path(root)
    lines = [f"{sha256_file(root / r)}  {r}\n" for r in list_files(root) if r != "MANIFEST.sha256"]
    (root / "MANIFEST.sha256").write_bytes("".join(lines).encode())


def parse_manifest(text: str) -> dict[str, str]:
    """Map each manifest path to its digest."""
    out = {}
    for line in text.splitlines():
        m = re.fullmatch(r"([0-9a-f]{64})  (.+)", line)
        if not m:
            raise InvalidPackageError(f"Malformed manifest line: {line[:80]!r}")
        out[m.group(2)] = m.group(1)
    return out


def parse_lock(text: str) -> dict[str, str]:
    """Map each locked package to its version."""
    return {
        re.sub(r"[-_.]+", "-", n).lower(): v
        for n, v in re.findall(r"^([A-Za-z0-9_.\-]+)==([^\s\\;]+)", text, re.M)
    }


def check_elf(head: bytes, rel: str) -> list[str]:
    """Require a 64-bit little-endian ELF for x86-64."""
    if head[:6] != b"\x7fELF\x02\x01" or int.from_bytes(head[18:20], "little") != 62:
        return [f"not an x86-64 Linux ELF object: {rel}"]
    return []


def check_content(rel: str, data: bytes) -> list[str]:
    """Return problems found in a file's content."""
    errs = []
    safetensors = data[8:10] == b'{"' and data[5:8] == b"\0\0\0"
    if safetensors or data.startswith(MODEL_MAGIC):
        errs.append(f"model weights: {rel}")
    if rel.endswith(".so"):
        errs += check_elf(data[:20], rel)
    if rel.startswith("frontend/dist/") and (
        b"sourceMappingURL" in data or b"sourcesContent" in data
    ):
        errs.append(f"source map reference: {rel}")
    if rel.endswith(".sh") and b"\r\n" in data:
        errs.append(f"CRLF line endings: {rel}")
    if SECRET.search(data):
        errs.append(f"possible secret: {rel}")
    return errs


def check_name(rel: str, component: str) -> list[str]:
    """Return problems with a file's name or location."""
    errs = []
    parts = rel.split("/")
    name, suffix = parts[-1], posixpath.splitext(parts[-1])[1].lower()
    if any(p in BAD_PARTS or p.endswith((".build", ".dist", ".onefile-build")) for p in parts):
        errs.append(f"forbidden path: {rel}")
    if suffix == ".py" and rel not in ALLOWED_PY:
        errs.append(f"python source: {rel}")
    if suffix in MODEL_SUFFIXES:
        errs.append(f"model weights are never packaged: {rel}")
    elif suffix in BAD_SUFFIX:
        errs.append(f"forbidden file type: {rel}")
    if name.startswith(".env"):
        errs.append(f"environment file: {rel}")
    if suffix == ".whl" and not rel.startswith("backend/wheels/"):
        errs.append(f"unexpected wheel: {rel}")
    root = ROOTS[component]
    if rel in ("RELEASE.json", "MANIFEST.sha256"):
        return errs
    wheel = component == "backend" and rel.startswith("backend/wheels/") and suffix == ".whl"
    known = rel in REQUIRED[component] or wheel
    if (component == "frontend" and not rel.startswith(root)) or (
        component != "frontend" and not known
    ):
        errs.append(f"unexpected file in {component} package: {rel}")
    return errs


def check_structure(files: set[str], component: str) -> list[str]:
    """Return problems caused by missing files."""
    errs = [f"missing file: {r}" for r in REQUIRED[component] if r not in files]
    if component == "backend" and not any(f.startswith("backend/wheels/") for f in files):
        errs.append("no runtime wheels in backend/wheels/")
    if component == "frontend" and not any(f.startswith("frontend/dist/assets/") for f in files):
        errs.append("no built assets in frontend/dist/assets/")
    return errs


def _wheel_errors(rel, fileobj):
    try:
        with zipfile.ZipFile(fileobj) as z:
            if any(n.startswith("app/") for n in z.namelist()):
                return [f"wheel contains app package: {rel}"]
    except zipfile.BadZipFile:
        return [f"corrupt wheel: {rel}"]
    return []


def validate_dir(root: Path, component: str) -> int:
    """Validate an unpacked package and return its file count."""
    root = Path(root)
    errs = [f"symlink: {p.relative_to(root).as_posix()}" for p in root.rglob("*") if p.is_symlink()]
    files = list_files(root)
    errs += check_structure(set(files), component)
    for rel in files:
        errs += check_name(rel, component)
        path = root / rel
        if rel.endswith(".whl"):
            errs += _wheel_errors(rel, path)
        elif path.stat().st_size > MAX_FILE:
            errs.append(f"file too large: {rel}")
        else:
            errs += check_content(rel, path.read_bytes())
    if "MANIFEST.sha256" in files:
        listed = parse_manifest((root / "MANIFEST.sha256").read_text(encoding="utf-8"))
        expected = set(files) - {"MANIFEST.sha256"}
        if set(listed) != expected:
            errs.append(f"manifest mismatch: {sorted(set(listed) ^ expected)[:5]}")
        errs += [
            f"checksum mismatch: {r}"
            for r, d in listed.items()
            if r in expected and sha256_file(root / r) != d
        ]
    else:
        errs.append("MANIFEST.sha256 missing")
    if errs:
        raise InvalidPackageError("Package validation failed:\n" + "\n".join(errs[:30]))
    return len(files)


def _info(name, epoch, mode):
    info = tarfile.TarInfo(name)
    info.mtime, info.mode, info.uid, info.gid = epoch, mode, 0, 0
    return info


def create_archive(root: Path, top: str, dest: Path, epoch: int = 0, level: int = 6) -> None:
    """Write a deterministic tar.gz of ``root`` under the directory ``top``."""
    root, dest = Path(root), Path(dest)
    tmp = dest.with_name(dest.name + ".partial")
    entries = [""] + sorted(p.relative_to(root).as_posix() for p in root.rglob("*"))
    try:
        with (
            open(tmp, "wb") as raw,
            gzip.GzipFile("", "wb", level, raw, mtime=epoch) as gz,
            tarfile.open(fileobj=gz, mode="w|", format=tarfile.GNU_FORMAT) as tar,
        ):
            for rel in entries:
                path = root / rel if rel else root
                name = f"{top}/{rel}" if rel else top
                if path.is_dir():
                    info = _info(name, epoch, 0o755)
                    info.type = tarfile.DIRTYPE
                    tar.addfile(info)
                else:
                    info = _info(name, epoch, 0o755 if rel in EXECUTABLES else 0o644)
                    info.size = path.stat().st_size
                    with open(path, "rb") as f:
                        tar.addfile(info, f)
        os.replace(tmp, dest)
    finally:
        if tmp.exists():
            tmp.unlink()


def _member(m: tarfile.TarInfo, top: str, errs: list[str]) -> str | None:
    """Return a file entry's relative path. Directories and rejected entries give None."""
    name = m.name.rstrip("/")
    if name != top and not name.startswith(top + "/"):
        errs.append(f"entry outside {top}/: {name}")
    elif ".." in name.split("/") or "\\" in name:
        errs.append(f"unsafe path: {name}")
    elif m.isreg():
        return name[len(top) + 1 :]
    elif not m.isdir():
        errs.append(f"unsupported entry type: {name}")
    return None


def inspect_archive(archive: Path, component: str, top: str) -> dict:
    """Validate an archive in one streaming pass. Returns metadata for deployment."""
    errs, digests, keep, size = [], {}, {}, 0
    wanted = {"MANIFEST.sha256", "RELEASE.json", "requirements.lock", "backend/requirements.lock"}
    try:
        with tarfile.open(archive, "r|gz") as tar:
            for m in tar:
                rel = _member(m, top, errs)
                if rel is None:
                    continue
                errs += check_name(rel, component)
                if rel in EXECUTABLES and not m.mode & 0o100:
                    errs.append(f"not executable: {rel}")
                f = tar.extractfile(m)
                size += m.size
                if rel.endswith(".whl"):
                    h = hashlib.sha256()
                    while chunk := f.read(1 << 20):
                        h.update(chunk)
                    digests[rel] = h.hexdigest()
                    continue
                if m.size > MAX_FILE:
                    errs.append(f"file too large: {rel}")
                    continue
                data = f.read()
                digests[rel] = hashlib.sha256(data).hexdigest()
                errs += check_content(rel, data)
                if rel in wanted:
                    keep[rel] = data.decode("utf-8", "replace")
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise InvalidPackageError(f"Unreadable archive {Path(archive).name}: {exc}") from None
    errs += check_structure(set(digests), component)
    if "MANIFEST.sha256" not in keep:
        errs.append("MANIFEST.sha256 missing")
    else:
        listed = parse_manifest(keep["MANIFEST.sha256"])
        actual = {k: v for k, v in digests.items() if k != "MANIFEST.sha256"}
        errs += [
            f"manifest mismatch: {k}"
            for k in sorted(set(listed) | set(actual))
            if listed.get(k) != actual.get(k)
        ]
    if errs:
        raise InvalidPackageError(f"{Path(archive).name} is invalid:\n" + "\n".join(errs[:30]))
    try:
        meta = json.loads(keep["RELEASE.json"])
    except ValueError:
        raise InvalidPackageError("RELEASE.json is not valid JSON") from None
    if not isinstance(meta, dict) or meta.get("release_id") != top:
        raise InvalidPackageError(f"RELEASE.json release_id does not match {top}")
    return {
        "manifest": {k: v for k, v in digests.items() if k != "MANIFEST.sha256"},
        "meta": meta,
        "unpacked_size": size,
        "lock": keep.get("requirements.lock") or keep.get("backend/requirements.lock", ""),
    }
