"""File operations executed on the target server.

This module is self-contained. Its source is streamed over SSH and run from memory as the SSH user
for every call. It writes only inside the releases, incoming and backups directories, and creates
the shared directories during a fresh deployment. Services are inspected with ``systemctl show``
and nothing else.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import posixpath
import re
import shlex
import shutil
import signal
import stat
import struct
import subprocess
import tarfile
import tempfile
import time
from collections.abc import Iterator

SO_NAME = "app.cpython-312-x86_64-linux-gnu.so"
LAYOUT = {
    "backend": [f"backend/{SO_NAME}", "backend/MIGRATIONS.json", "backend/requirements.lock"],
    "frontend": ["frontend/serve_frontend.py", "frontend/dist/index.html"],
    "worker": [f"worker/{SO_NAME}", "bin/run-worker.sh", "requirements.lock", "MODULES.txt"],
}
RELEASE_FILES = ["RELEASE.json", "MANIFEST.sha256"]
STORAGE_KEYS = (
    "STORAGE_ROOT", "ORIGINALS_DIR", "DERIVATIVES_DIR", "THUMBNAILS_DIR",
    "TRANSCRIPTS_DIR", "REPORTS_DIR", "MANIFESTS_DIR",
)  # fmt: skip
UNIT_CONFIG = (
    "FragmentPath,DropInPaths,User,Group,WorkingDirectory,ExecStart,Environment,EnvironmentFiles"
)
UNIT_STATE = "LoadState,ActiveState,UnitFileState,MainPID,InvocationID"
STATE_FILE = ".deployment.json"
MARKER = "dfdeploy"
RELEASE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]*")
MANIFEST_RE = re.compile(r"([0-9a-f]{64}) [ *](.+)")
CHECKSUM_FAILED = "SHA-256 verification failed. The release was not activated."
UNRECOGNIZED = (
    "Target directory exists but does not contain a recognized deployment structure. "
    "Manual inspection is required."
)
# Variables through which the application locates local model weights.
MODEL_VARS = ("EMBEDDING_MODEL", "HF_HOME", "HF_HUB_CACHE", "SENTENCE_TRANSFORMERS_HOME")
# Caches that a running service may create inside a model directory.
CACHE_DIRS = {".locks", "locks", "xet", ".cache"}
NEW_FILE = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
MUTATING = {"begin", "backup", "install", "prepare", "commit", "rollback", "cleanup"}


class AgentError(Exception):
    """An expected failure, reported to the client with guidance."""

    def __init__(self, message: str, action: str = "", detail: str = "", kind: str = ""):
        super().__init__(message)
        self.action, self.detail, self.kind = action, detail, kind


def need(condition, message: str, action: str = "", detail: str = "") -> None:
    """Raise ``AgentError`` unless ``condition`` holds."""
    if not condition:
        raise AgentError(message, action, detail)


def need_checksum(ok, detail: str, action: str = "") -> None:
    """Raise a checksum failure unless ``ok`` holds."""
    if not ok:
        raise AgentError(CHECKSUM_FAILED, action, detail, "checksum")


def join(base: str, *parts: str) -> str:
    """Join server paths with forward slashes."""
    return "/".join([base.rstrip("/"), *parts])


def within(child: str, parent: str) -> bool:
    """Return whether ``child`` equals or lies below ``parent``."""
    return child == parent or child.startswith(parent.rstrip("/") + "/")


def safe_relative(rel: str) -> bool:
    """Return whether a manifest or archive path stays inside its tree."""
    parts = rel.split("/")
    return not rel.startswith("/") and "\\" not in rel and ".." not in parts and "" not in parts


def sha256(path: str) -> str:
    """Return the SHA-256 of a file."""
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def read(path: str) -> str:
    """Read a UTF-8 text file."""
    with open(path, encoding="utf-8") as f:
        return f.read()


def write_new(path: str, text: str, mode: int = 0o640) -> None:
    """Create a file durably, refusing to replace an existing one."""
    with os.fdopen(os.open(path, NEW_FILE, mode), "wb") as f:
        f.write(text.encode())
        f.flush()
        os.fsync(f.fileno())


def write_json(path: str, data: dict) -> None:
    """Atomically create or replace one of this tool's JSON records."""
    fd, tmp = tempfile.mkstemp(prefix=".dfdeploy-", dir=posixpath.dirname(path))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write((json.dumps(data, indent=2) + "\n").encode())
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o640)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def now() -> str:
    """UTC timestamp for records."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def gigabytes(size: int) -> str:
    """Format a size in GB."""
    return f"{size / 2**30:.2f} GB"


def read_env(path: str) -> dict[str, str]:
    """Parse a systemd-style environment file."""
    env = {}
    for line in read(path).splitlines():
        line = line.strip()
        if not line or line[0] in "#;" or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        env[key.strip()] = value
    return env


def scrub(text: str, env: dict[str, str]) -> str:
    """Mask secret environment values in text sent back to the client."""
    for key, value in sorted(env.items(), key=lambda item: -len(item[1])):
        if len(value) >= 4 and re.search(
            r"(?i)PASS|SECRET|TOKEN|KEY|URL|RESULT_BACKEND|DSN|CRED", key
        ):
            text = text.replace(value, f"<{key}>")
            match = re.search(r"://[^\s:/@]*:([^\s/]+)@", value)
            if match and len(match.group(1)) >= 4:
                text = text.replace(match.group(1), "***")
    return re.sub(r"(://[^\s:/@]*):[^\s/]+@", r"\1:***@", text)


def identity(path: str) -> list[int] | None:
    """Inode, mode and ownership of a protected path."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return [st.st_dev, st.st_ino, st.st_mode, st.st_uid, st.st_gid]


def tree_digest(root: str) -> str:
    """Digest names, sizes, times and modes below a model directory without reading weights."""
    digest = hashlib.sha256()
    for folder, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in CACHE_DIRS)
        for name in sorted(files):
            path = os.path.join(folder, name)
            with contextlib.suppress(FileNotFoundError):  # the absence changes the digest
                st = os.lstat(path)
                rel = os.path.relpath(path, root)
                digest.update(
                    f"{rel}|{st.st_size}|{st.st_mtime_ns}|{st.st_mode}|{st.st_uid}|{st.st_gid}\n".encode()
                )
    return digest.hexdigest()


def read_release(root: str) -> dict:
    """Return the RELEASE.json of a release, or {} when it cannot be read."""
    try:
        data = json.loads(read(join(root, "RELEASE.json")))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def nearest_existing(path: str) -> str:
    """Return ``path`` or its closest existing ancestor."""
    while not os.path.exists(path) and posixpath.dirname(path) != path:
        path = posixpath.dirname(path)
    return path


# ---------------------------------------------------------------- manifests and copies


def read_manifest(root: str) -> dict[str, str]:
    """Parse ``MANIFEST.sha256`` into {relative path: digest}."""
    entries = {}
    for line in read(join(root, "MANIFEST.sha256")).splitlines():
        match = MANIFEST_RE.fullmatch(line)
        rel = re.sub(r"^\./", "", match.group(2)) if match else ""
        need_checksum(
            match and safe_relative(rel), f"invalid manifest line in {root}: {line[:80]!r}"
        )
        entries[rel] = match.group(1)
    need_checksum(entries, f"empty manifest in {root}")
    return entries


def member(root: str, rel: str) -> str:
    """Resolve a manifest member, refusing symbolic links."""
    path = join(root, rel)
    inside = os.path.realpath(path) == os.path.join(os.path.realpath(root), *rel.split("/"))
    need_checksum(inside and os.path.isfile(path), f"{path} is missing or is a link")
    return path


def check_manifest(root: str, action: str = "") -> int:
    """Verify every listed file and return the count."""
    entries = read_manifest(root)
    for rel, digest in entries.items():
        need_checksum(
            sha256(member(root, rel)) == digest, f"{join(root, rel)} does not match", action
        )
    return len(entries)


def missing_layout(root: str, components) -> list[str]:
    """List the essential files absent from a release tree."""
    wanted = RELEASE_FILES + [rel for comp in components for rel in LAYOUT[comp]]
    return [rel for rel in wanted if not os.path.isfile(join(root, rel))]


def copy_release(source: str, dest: str, link_wheels: bool) -> None:
    """Copy exactly the manifest files of a release. Runtime files such as .venv are skipped."""
    make_dir(dest)
    for rel in [*read_manifest(source), "MANIFEST.sha256"]:
        src, out = member(source, rel), join(dest, rel)
        make_dirs(posixpath.dirname(out), dest)
        # Wheels are immutable inputs addressed by hash, so linking avoids gigabytes of copies.
        if link_wheels and rel.endswith(".whl"):
            with contextlib.suppress(OSError):  # fall back to a copy when linking is impossible
                os.link(src, out)
                continue
        with open(src, "rb") as fin, os.fdopen(os.open(out, NEW_FILE, 0o600), "wb") as fout:
            shutil.copyfileobj(fin, fout, 1 << 20)
        os.chmod(out, 0o750 if os.stat(src).st_mode & 0o100 else 0o640)


def make_dir(path: str) -> None:
    """Create a directory that only its owner can change and its group can read."""
    os.mkdir(path, 0o700)
    os.chmod(path, 0o750)  # noqa: S103 - the service group needs read access


def make_dirs(path: str, stop: str) -> None:
    """Create directories below ``stop`` with the release mode, unaffected by the umask."""
    if path == stop or os.path.isdir(path):
        return
    make_dirs(posixpath.dirname(path), stop)
    make_dir(path)


def backup_size(root: str) -> int:
    """Bytes needed to back up a release."""
    return sum(
        os.path.getsize(member(root, rel))
        for rel in read_manifest(root)
        if not rel.endswith(".whl")
    )


# ---------------------------------------------------------------- services (read-only)


def exec_argv(value: str) -> str:
    """Extract the stable command line from ``systemctl show`` output."""
    return " ; ".join(re.findall(r"argv\[\]=(.*?) ; ignore_errors", value))


def service_path(props: dict[str, str]) -> str:
    """The location a service loads its code from."""
    workdir = props.get("WorkingDirectory", "").lstrip("-!")
    if workdir:
        return posixpath.normpath(workdir)
    paths = [arg.split("=")[-1] for arg in exec_argv(props.get("ExecStart", "")).split()]
    paths = [p for p in paths if p.startswith("/")]
    return posixpath.normpath(paths[-1]) if paths else ""


def release_of(path: str, releases: str) -> str:
    """Name of the release containing ``path``, or ''."""
    if path.startswith(releases + "/"):
        return path[len(releases) + 1 :].split("/")[0]
    return ""


def group_read_acl(mode: int, gid: int) -> bytes:
    """Encode a Linux POSIX access ACL that keeps ``mode`` and adds read access for ``gid``."""
    none = 0xFFFFFFFF
    # (tag, permissions, id): owner, owning group, named group, mask, others
    entries = [(0x01, (mode >> 6) & 7, none), (0x04, (mode >> 3) & 7, none),
               (0x08, 5 if mode & 0o100 else 4, gid), (0x10, (mode >> 3) & 7, none),
               (0x20, mode & 7, none)]  # fmt: skip
    return struct.pack("<I", 2) + b"".join(struct.pack("<HHI", *entry) for entry in entries)


class System:
    """Host facilities, replaceable in tests."""

    def run(self, cmd: list[str], cwd=None, data=None, timeout=1800, env=None) -> tuple[int, str]:
        """Run a command without a shell and return its exit code and combined output."""
        try:
            r = subprocess.run(
                cmd, cwd=cwd, env=env, input=data,
                stdin=None if data is not None else subprocess.DEVNULL,
                capture_output=True, text=True, errors="replace", timeout=timeout,
            )  # fmt: skip
        except (OSError, subprocess.TimeoutExpired) as exc:
            return 127, str(exc)
        return r.returncode, r.stdout + r.stderr

    def user(self) -> str:
        """Name of the executing account."""
        import pwd

        return pwd.getpwuid(os.geteuid()).pw_name

    def hostname(self) -> str:
        """Host name of the server."""
        return os.uname().nodename

    def machine(self) -> str:
        """CPU architecture of the server."""
        return os.uname().machine

    def which(self, command: str) -> str | None:
        """Locate a command on PATH."""
        return shutil.which(command)

    def free(self, path: str) -> int:
        """Free bytes on the filesystem holding ``path``."""
        return shutil.disk_usage(path).free

    def writable(self, path: str) -> bool:
        """Whether this account can create entries in a directory."""
        return os.access(path, os.W_OK | os.X_OK)

    def serialize(self, path: str) -> None:
        """Hold an exclusive lock until exit, so later calls wait for an orphaned earlier one."""
        import fcntl

        fcntl.flock(os.open(path, os.O_RDONLY), fcntl.LOCK_EX)

    def symlink(self, target: str, link: str) -> None:
        """Create a symbolic link."""
        os.symlink(target, link)

    def readlink(self, link: str) -> str | None:
        """Target of a symbolic link, or None."""
        return os.readlink(link) if os.path.islink(link) else None

    def has_group(self, group: str) -> bool:
        """Whether a group exists."""
        import grp

        try:
            grp.getgrnam(group)
        except KeyError:
            return False
        return True

    def foreign_group(self, path: str) -> str:
        """Group of ``path`` when it differs from this account's primary group."""
        import grp

        gid = os.stat(path).st_gid
        if gid == os.getegid():
            return ""
        try:
            return grp.getgrgid(gid).gr_name
        except KeyError:
            return ""

    def share(self, tree: str, group: str) -> bool:
        """Give ``group`` read access to a new tree, through group ownership or an ACL.

        The ACL is written directly so that the optional ``acl`` package is not needed.
        """
        import grp

        gid = grp.getgrnam(group).gr_gid
        if os.geteuid() == 0 or gid in (os.getegid(), *os.getgroups()):
            return self.run(["chgrp", "-R", "-h", group, tree])[0] == 0
        paths = [tree]
        for folder, dirs, files in os.walk(tree):
            paths += [join(folder, name) for name in dirs + files]
        try:
            for path in paths:
                st = os.lstat(path)
                if not stat.S_ISLNK(st.st_mode):
                    os.setxattr(path, "system.posix_acl_access", group_read_acl(st.st_mode, gid))
        except OSError:
            return False
        return True


def parse_show(output: str) -> dict[str, str]:
    """Parse ``Key=Value`` lines from ``systemctl show``."""
    props: dict[str, str] = {}
    for line in output.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            props[key] = f"{props[key]}\n{value}" if key in props else value
    return props


def unit_environment(value: str) -> dict[str, str]:
    """Parse the Environment= property."""
    try:
        items = shlex.split(value)
    except ValueError:
        return {}
    return dict(item.split("=", 1) for item in items if "=" in item)


@contextlib.contextmanager
def temporary_tree(path: str) -> Iterator[str]:
    """Provide a scratch path that is removed if it was not moved away."""
    try:
        yield path
    finally:
        if os.path.isdir(path):
            shutil.rmtree(path)


class Agent:
    """The operations offered to the client for one deployment run."""

    def __init__(self, ctx: dict, system: System | None = None):
        self.c = ctx
        self.sys = system or System()
        self.release = ctx.get("release", "")
        need(not self.release or RELEASE_RE.fullmatch(self.release), "Invalid release name.")
        self.rel_dir = join(ctx["releases"], self.release)
        self.stage = join(ctx["incoming"], f".dfdeploy-{ctx['token']}")
        self.lock = join(ctx["incoming"], ".dfdeploy.lock")
        self.state_path = join(ctx["releases"], STATE_FILE)

    def key(self, name: str) -> str:
        """Qualified configuration key for messages."""
        return f"{self.c['section']}.{name}"

    @property
    def managed(self) -> dict[str, str]:
        """Directories this tool writes into."""
        return {f"{n}_dir": self.c[n] for n in ("releases", "incoming", "backups")}

    @property
    def shared(self) -> dict[str, str]:
        """Shared paths that are preserved."""
        paths = {"shared_dir": self.c["shared"], "storage_dir": self.c["storage"]}
        paths["env_file"] = self.c["env"]
        if self.c.get("venv"):
            paths["venv_dir"] = self.c["venv"]
        paths.update({f"model_dirs.{label}": d for label, d in self.c["models"].items()})
        return paths

    def sh(self, cmd: list[str], what: str, **kwargs) -> str:
        """Run a helper command or fail with its output."""
        code, out = self.sys.run(cmd, **kwargs)
        need(
            code == 0,
            f"{what} on {self.c['server']} failed (exit {code}).",
            detail=scrub(out.strip()[-1500:], self.env()),
        )
        return out

    def env(self) -> dict[str, str]:
        """Shared configuration, empty when unavailable."""
        try:
            return read_env(self.c["env"])
        except (OSError, UnicodeDecodeError):
            return {}

    # ------------------------------------------------------------ inspection

    def services(self) -> dict[str, dict]:
        """Read the configuration and state of each configured service."""
        found = {}
        for comp, unit in self.c["services"].items():
            code, out = self.sys.run(
                ["systemctl", "show", unit, "-p", f"{UNIT_STATE},{UNIT_CONFIG}"], timeout=60
            )
            props = parse_show(out)
            info = {"unit": unit, "found": code == 0 and props.get("LoadState") == "loaded"}
            if info["found"]:
                config = {k: props.get(k, "") for k in UNIT_CONFIG.split(",")}
                config["ExecStart"] = exec_argv(config["ExecStart"])
                fingerprint = [json.dumps(config, sort_keys=True)]
                for f in (config["FragmentPath"] + " " + config["DropInPaths"]).split():
                    if os.path.isfile(f) and os.access(f, os.R_OK):
                        fingerprint.append(sha256(f))
                path = service_path(props)
                info.update(
                    path=path,
                    release=release_of(path, self.c["releases"]),
                    inside=bool(path) and within(path, self.c["root"]),
                    active=props.get("ActiveState", ""),
                    invocation=props.get("InvocationID", ""),
                    fingerprint=hashlib.sha256("".join(fingerprint).encode()).hexdigest(),
                )
            found[comp] = info
        return found

    def state(self) -> dict:
        """This tool's record of selected releases, empty before its first deployment."""
        if not os.path.lexists(self.state_path):
            return {}
        try:
            data = json.loads(read(self.state_path))
        except (OSError, ValueError):
            data = {}
        valid = isinstance(data, dict) and data.get("managed_by") == MARKER
        names = [*data.get("history", []), data.get("selected", "")] if valid else []
        need(
            valid and all(not n or RELEASE_RE.fullmatch(n) for n in names),
            f"The deployment record {self.state_path} is damaged.",
            "Inspect that file on the server.",
        )
        return data

    def installed(self) -> list[str]:
        """Recognized releases, oldest first."""
        base = self.c["releases"]
        if not os.path.isdir(base):
            return []
        names = [
            n
            for n in os.listdir(base)
            if RELEASE_RE.fullmatch(n)
            and not os.path.islink(join(base, n))
            and not missing_layout(join(base, n), self.c["components"])
        ]
        return sorted(names, key=lambda n: (os.path.getmtime(join(base, n, "RELEASE.json")), n))

    def _only_layout(self) -> bool:
        """Whether the root holds nothing but the configured skeleton."""
        expected = [*self.managed.values(), *self.shared.values()]

        def clean(folder: str) -> bool:
            for name in os.listdir(folder):
                path = join(folder, name)
                if path == self.c["releases"] and os.path.isdir(path):
                    if set(os.listdir(path)) - {STATE_FILE}:
                        return False
                elif path in expected:
                    continue
                elif not any(e.startswith(path + "/") for e in expected):
                    return False
                elif os.path.islink(path) or not os.path.isdir(path) or not clean(path):
                    return False
            return True

        return clean(self.c["root"])

    def detect(self, services: dict[str, dict]) -> dict:
        """Classify the target as fresh or existing and identify the current release."""
        c = self.c
        hint = f"Check {self.key('production_root')} and {self.key('releases_dir')}."
        if not os.path.lexists(c["root"]):
            return {"mode": "fresh", "reason": f"{c['root']} does not exist", "releases": []}
        need(os.path.isdir(c["root"]), UNRECOGNIZED, hint, f"{c['root']} is not a directory")
        need(
            os.access(c["root"], os.R_OK | os.X_OK),
            f"{c['root']} cannot be accessed by {self.sys.user()}.",
            f"Ask an administrator to grant access, or change {self.key('username')}.",
        )
        for key, path in self.managed.items():
            if os.path.lexists(path):
                need(
                    os.path.isdir(path) and not os.path.islink(path),
                    UNRECOGNIZED,
                    f"Check {self.key(key)}.",
                    f"{path} is not a plain directory",
                )
            real = os.path.realpath(path).replace(os.sep, "/")
            real_root = os.path.realpath(c["root"]).replace(os.sep, "/")
            need(
                real == real_root + path[len(c["root"]) :],
                UNRECOGNIZED,
                hint,
                f"{path} is behind a link",
            )
        state = self.state()
        names = self.installed()
        if not names and not state.get("selected"):
            need(
                self._only_layout(),
                UNRECOGNIZED,
                hint,
                f"no recognizable release in {c['releases']}",
            )
            reason = f"{c['root']} holds no release yet"
            return {"mode": "fresh", "reason": reason, "releases": []}

        current, source = state.get("selected", ""), "deployment record"
        if not current:
            used = [s["release"] for s in services.values() if s.get("release") in names]
            current, source = (used[0], "service configuration") if used else (names[-1], "newest")
        layout = RELEASE_FILES
        if current in names:
            layout = sorted(os.listdir(join(c["releases"], current)))
        return {
            "mode": "existing", "releases": names, "current": current, "source": source,
            "layout": layout, "provisioned": state.get("provisioned", True),
        }  # fmt: skip

    def model_paths(self) -> dict[str, str]:
        """Configured model directories and those named by the shared configuration."""
        paths = {f"model_dirs.{k}": d for k, d in self.c["models"].items()}
        env = {k.upper(): v for k, v in self.env().items()}
        for var in MODEL_VARS:
            value = env.get(var, "")
            if value.startswith("/") and posixpath.normpath(value) not in paths.values():
                paths[var] = posixpath.normpath(value)
        return paths

    def fingerprint(self) -> dict:
        """Facts about shared resources that must not change."""
        facts = {key: identity(path) for key, path in self.shared.items() if os.path.exists(path)}
        for key, path in self.model_paths().items():
            if os.path.isdir(path):
                facts[f"{key} content"] = tree_digest(path)
        if os.path.isfile(self.c["env"]) and os.access(self.c["env"], os.R_OK):
            facts["env_file content"] = sha256(self.c["env"])
        return facts

    def unrelated(self) -> list[str]:
        """Entries at the top of the root that this tool never touches."""
        root, known = self.c["root"], [*self.managed.values(), *self.shared.values()]
        if not os.path.isdir(root):
            return []
        return sorted(
            n for n in os.listdir(root) if not any(within(k, join(root, n)) for k in known)
        )

    def ready(self) -> list[str]:
        """Names of shared runtime prerequisites that are absent."""
        c, absent = self.c, []
        hidden = not os.access(nearest_existing(c["env"]), os.X_OK)
        if not hidden and not os.path.isfile(c["env"]):
            absent.append("env_file")
        if not os.path.isdir(c["storage"]):
            absent.append("storage_dir")
        if c.get("venv") and not os.path.isfile(join(c["venv"], "bin/celery")):
            absent.append("venv_dir")
        return absent

    def check_space(self, required: int) -> int:
        """Fail when the target filesystem lacks room."""
        free = self.sys.free(nearest_existing(self.c["releases"]))
        need(
            free >= required,
            f"Insufficient disk space on {self.c['server']}. Required: {gigabytes(required)}. "
            f"Available: {gigabytes(free)}.",
            f"Free space under {self.c['root']} or review {self.key('min_free_mb')}.",
        )
        return free

    def check_env(self, warnings: list[str]) -> bool:
        """Validate the shared configuration. Values never leave the server."""
        c = self.c
        if not os.access(c["env"], os.R_OK):
            warnings.append(
                f"{c['env']} is not readable by {self.sys.user()}; its settings were not checked"
            )
            return False
        env = {k.upper(): v for k, v in read_env(c["env"]).items()}
        fix = f"Have an administrator correct {c['env']} ({self.key('env_file')})."
        missing = [k for k in c["required_env"] if not env.get(k.upper())]
        need(not missing, "Shared configuration is missing: " + ", ".join(missing) + ".", fix)
        for k in STORAGE_KEYS:
            value = env.get(k, "")
            need(
                value.startswith("/") and within(posixpath.normpath(value), c["storage"]),
                f"{k} in the shared configuration is not inside {c['storage']}.",
                f"Verify {self.key('storage_dir')}. {fix}",
            )
        for label, var in c["model_env"].items():
            if posixpath.normpath(env.get(var.upper()) or ".") != c["models"][label]:
                warnings.append(
                    f"{var} in the shared configuration does not match "
                    f"{self.key('model_dirs.' + label)}. The application keeps using {var}"
                )
        return True

    def _foreign_release(self, services: dict[str, dict]) -> dict[str, str]:
        """Releases that services load from another installation, as {name: directory}."""
        # The other installation is assumed to use the same relative releases path.
        tail = re.escape(self.c["releases"][len(self.c["root"]) + 1 :])
        found = {}
        for info in services.values():
            match = re.match(rf"(/.*?/{tail}/([^/]+))", info.get("path", ""))
            if match and not info.get("inside"):
                found[match.group(2)] = match.group(1)
        return found

    def _contracts(self, target: dict, services: dict[str, dict]) -> dict:
        """Compatibility metadata of the releases that are selected or in use."""
        names = {target.get("current", "")} | {s.get("release", "") for s in services.values()}
        dirs = {n: join(self.c["releases"], n) for n in sorted(names - {""})}
        dirs.update(self._foreign_release(services))
        return {n: read_release(d).get("compatibility") for n, d in dirs.items()}

    def op_preflight(self, args: dict) -> dict:
        """Check the target without changing it."""
        c, warnings = self.c, []
        host = self.sys.hostname()
        need(
            c["hostname"] and host == c["hostname"],
            f"Connected to host '{host}', but expected '{c['hostname']}'.",
            f"Verify {self.key('host')} and {self.key('expected_hostname')}.",
        )
        need(self.sys.machine() == "x86_64", f"{c['server']} is not an x86_64 host.")
        if c["group"]:
            need(self.sys.has_group(c["group"]), f"Group '{c['group']}' does not exist.",
                 f"Verify {self.key('release_group')}.")  # fmt: skip
        for dep in c["deps"]:
            if dep.endswith(".service"):
                show = ["systemctl", "show", dep, "-p", "ActiveState"]
                ok = "ActiveState=active" in self.sys.run(show, timeout=60)[1]
            else:
                ok = bool(self.sys.which(dep))
            need(ok, f"Required dependency '{dep}' is unavailable on {c['server']}.",
                 f"Provide it, or correct {self.key('required_dependencies')}.")  # fmt: skip

        services = self.services()
        target = self.detect(services)
        self._check_lock()
        self._check_access()
        need(
            not self.release or not os.path.lexists(self.rel_dir),
            f"Release {self.release} already exists at {self.rel_dir}.",
            "Merge a change into main or pass a different --version. Existing releases are never overwritten.",
        )

        absent = self.ready()
        strict = target["mode"] == "existing" and target["provisioned"]
        for key in absent:
            where = self.shared[key]
            need(not strict, f"{self.key(key)} not found: {where}.", f"Verify {self.key(key)}.")
            if key != "storage_dir":
                warnings.append(
                    f"{where} does not exist yet ({self.key(key)}). Provide it before use"
                )
        env_ok = "env_file" not in absent and self.check_env(warnings)
        self._check_separation()
        target["validate"] = env_ok and not absent
        target["provisioned"] = not absent

        free = self.check_space(args.get("need_bytes", 0) + self._pending_backup(target))
        if os.path.isdir(c["incoming"]):
            left = sorted(f for f in os.listdir(c["incoming"]) if f.startswith(".dfdeploy-"))
            if left:
                warnings.append(f"Leftover staging in {c['incoming']}: {', '.join(left)}")
        return {
            "host": host, "contracts": self._contracts(target, services),
            "missing_models": {k: d for k, d in c["models"].items() if not os.path.isdir(d)},
            "target": target, "services": services, "free": free,
            "fingerprint": self.fingerprint(), "unrelated": self.unrelated(), "warnings": warnings,
        }  # fmt: skip

    def _check_separation(self) -> None:
        """Refuse shared data or models that resolve, through links, into a managed directory."""
        protected = {"shared_dir": self.c["shared"], "storage_dir": self.c["storage"],
                     "env_file": self.c["env"], **self.model_paths()}  # fmt: skip
        for name, path in protected.items():
            real = os.path.realpath(path).replace(os.sep, "/")
            for key, managed in self.managed.items():
                own = os.path.realpath(managed).replace(os.sep, "/")
                need(
                    not (within(real, own) or within(own, real)),
                    f"{path} ({name}) overlaps {managed} on {self.c['server']}.",
                    f"Keep shared data and models apart from {self.key(key)}, also verify "
                    f"{self.key('shared_dir')} and {self.key('env_file')}.",
                )

    def _check_lock(self) -> None:
        if os.path.exists(self.lock):
            raise AgentError(
                f"Another deployment holds {self.lock}.",
                "Wait for it to finish. Delete that file only if no deployment is running.",
                read(self.lock).strip(),
            )

    def _check_access(self) -> None:
        parent = posixpath.dirname(self.c["root"])
        need(
            os.path.isdir(parent),
            f"The parent directory {parent} does not exist on {self.c['server']}.",
            f"Create it on the server, or correct {self.key('production_root')}.",
        )
        devices = set()
        for key, path in self.managed.items():
            base = nearest_existing(path)
            need(
                self.sys.writable(base),
                f"{self.sys.user()} cannot write to {base}.",
                f"Ask an administrator for write access, or change {self.key(key)}.",
            )
            if key != "backups_dir":
                devices.add(os.stat(base).st_dev)
        need(
            len(devices) == 1,
            "releases_dir and incoming_dir are on different filesystems.",
            f"Place {self.key('incoming_dir')} on the same filesystem as {self.key('releases_dir')}.",
        )

    # ------------------------------------------------------------ staging

    def _create(self, path: str, created: list[str]) -> None:
        stop = posixpath.dirname(self.c["root"])
        if within(path, stop) and path != stop and not os.path.lexists(path):
            self._create(posixpath.dirname(path), created)
            make_dir(path)
            created.append(path)

    def _undo_created(self, created: list[str]) -> None:
        for path in reversed(created):
            with contextlib.suppress(OSError):  # rmdir only removes empty directories
                os.rmdir(path)

    def op_begin(self, args: dict) -> dict:
        """Create missing directories, take the lock and open a private staging area."""
        c, created = self.c, []
        target = self.detect(self.services())
        need(
            (target["mode"], target.get("current", "")) == (args["mode"], args.get("current", "")),
            "The target changed while this run was in progress.",
            "Run the command again.",
        )
        self.check_space(args.get("need_bytes", 0) + self._pending_backup(target))
        fresh = target["mode"] == "fresh"
        wanted = list(self.managed.values())
        if fresh:
            wanted = [c["root"], *wanted, c["shared"], c["storage"], posixpath.dirname(c["env"])]
        locked = False
        try:
            for path in wanted:
                self._create(path, created)
            stamp = f"{c['token']} {self.release or 'rollback'} {now()}\n"
            write_new(self.lock, stamp, 0o600)
            locked = True
            need(not self.release or not os.path.lexists(self.rel_dir),
                 f"Release already exists: {self.rel_dir}.")  # fmt: skip
            os.mkdir(self.stage, 0o700)
            write_json(join(self.stage, "created"), {"paths": created})
            write_json(join(self.stage, "plan"), {"current": target.get("current", "")})
        except (OSError, AgentError) as exc:
            if locked:
                os.remove(self.lock)
            self._undo_created(created)
            if isinstance(exc, FileExistsError) and os.path.exists(self.lock):
                self._check_lock()
            raise
        return {"stage": self.stage, "created": created}

    def _owned(self) -> bool:
        return os.path.isfile(self.lock) and read(self.lock).split()[0] == self.c["token"]

    def _need_lock(self) -> None:
        need(self._owned(), "This run no longer holds the deployment lock.")

    def _current(self) -> str:
        return json.loads(read(join(self.stage, "plan")))["current"]

    def _upload(self, name: str) -> str:
        need(safe_relative(name) and "/" not in name, f"Invalid upload name {name!r}.")
        path = join(self.stage, "in-" + name)
        need_checksum(os.path.isfile(path), f"upload {name} is missing")
        return path

    def op_verify_upload(self, args: dict) -> dict:
        """Hash an uploaded archive."""
        self._need_lock()
        path = self._upload(args["name"])
        return {"sha256": sha256(path)}

    # ------------------------------------------------------------ backup

    def backup_dir(self, release: str) -> str:
        """Backup location of one release."""
        return join(self.c["backups"], release)

    def _pending_backup(self, target: dict) -> int:
        current = target.get("current", "")
        if (
            self.release
            and current in target["releases"]
            and not os.path.isdir(self.backup_dir(current))
        ):
            return backup_size(join(self.c["releases"], current))
        return 0

    def op_backup(self, _args: dict) -> dict:
        """Save a verified copy of the current release's artifacts."""
        self._need_lock()
        current = self._current()
        source, dest = join(self.c["releases"], current), self.backup_dir(current)
        result = {"path": dest, "release": current}
        if os.path.lexists(dest):
            need(
                not os.path.islink(dest), f"{dest} is a link.", f"Check {self.key('backups_dir')}."
            )
            hint = f"Inspect the earlier backup at {dest}."
            result.update(files=check_manifest(dest, hint), reused=True)
            if os.path.isdir(source):
                need_checksum(
                    read_manifest(source) == read_manifest(dest),
                    f"{dest} differs from {source}",
                    hint,
                )
            return result
        hint = f"Inspect {source}. Nothing was deployed."
        need(os.path.isdir(source), f"Current release {source} is missing.", hint)
        try:
            with temporary_tree(join(self.stage, "backup")) as tmp:
                copy_release(source, tmp, link_wheels=True)
                result.update(files=check_manifest(tmp, hint), reused=False)
                try:
                    os.rename(tmp, dest)
                except OSError:
                    if os.stat(self.stage).st_dev == os.stat(self.c["backups"]).st_dev:
                        raise
                    with temporary_tree(
                        join(self.c["backups"], f".dfdeploy-{self.c['token']}")
                    ) as alt:
                        copy_release(tmp, alt, link_wheels=False)
                        os.rename(alt, dest)
        except AgentError as exc:
            exc.action = hint
            if exc.kind == "checksum":
                raise AgentError(
                    f"Cannot back up {current}: its files do not match MANIFEST.sha256.",
                    hint,
                    exc.detail,
                    "checksum",
                ) from None
            raise
        return result

    # ------------------------------------------------------------ install

    def op_install(self, args: dict) -> dict:
        """Extract and verify in staging, then move the complete tree into place."""
        self._need_lock()
        metadata: dict[str, bytes] = {}
        metas, manifest = {}, {}
        tree = join(self.stage, "tree")
        make_dir(tree)
        for arc in args["archives"]:
            path = self._upload(arc["name"])
            need_checksum(
                sha256(path) == arc["sha256"], f"{arc['name']} changed before installation"
            )
            metadata.clear()
            merge = arc["component"] != "worker"
            extract(path, arc["top"], tree, metadata if merge else None)
            if merge:
                metas[arc["component"]] = json.loads(metadata["RELEASE.json"])
                for line in metadata["MANIFEST.sha256"].decode().splitlines():
                    digest, rel = line.split("  ", 1)
                    manifest[rel] = digest
        components = [arc["component"] for arc in args["archives"]]
        if metas:
            write_merged(tree, components, metas, manifest)
        absent = missing_layout(tree, components)
        need(not absent, "The release layout is incomplete: " + ", ".join(absent) + ".")
        count = check_manifest(tree)
        need(not os.path.lexists(self.rel_dir), f"Release already exists: {self.rel_dir}.")
        write_new(join(self.stage, "installed"), self.release, 0o600)
        os.rename(tree, self.rel_dir)
        return {"files": count, "path": self.rel_dir}

    def _setup_backend(self, root: str) -> None:
        backend = join(root, "backend")
        self.sh([self.c["python"], "-m", "venv", ".venv"], "Virtualenv creation", cwd=backend)
        pip = [".venv/bin/python", "-m", "pip"]
        install = ["install", "-q", "--disable-pip-version-check", "--no-cache-dir", "--no-index",
                   "--find-links", "wheels", "--require-hashes", "--no-deps", "-r",
                   "requirements.lock"]  # fmt: skip
        self.sh(pip + install, "Offline dependency installation", cwd=backend, timeout=3600)
        self.sh(pip + ["check", "--disable-pip-version-check"], "pip check", cwd=backend)
        # On a fresh target the link may dangle until an administrator provides the file.
        self.sys.symlink(self.c["env"], join(backend, ".env"))

    def _grant(self, root: str) -> list[str]:
        group = self.c["group"] or self.sys.foreign_group(self.c["releases"])
        if not group or self.sys.share(root, group):
            return []
        text = f"{self.sys.user()} cannot give group '{group}' read access to {root}"
        need(
            not self.c["group"],
            text + ".",
            f"Add {self.sys.user()} to that group, or clear {self.key('release_group')}.",
        )
        return [f"{text}. An administrator must grant it before the service can use the release"]

    def op_prepare(self, _args: dict) -> dict:
        """Create the backend runtime and grant group access to the new release."""
        self._need_lock()
        if "backend" in self.c["components"]:
            self._setup_backend(self.rel_dir)
        return {"warnings": self._grant(self.rel_dir)}

    def op_probe(self, args: dict) -> dict:
        """Validate the runtime as the SSH user, without starting any service."""
        self._need_lock()
        c, comp = self.c, args["component"]
        show = ["systemctl", "show", c["services"].get(comp, ""), "-p", "Environment"]
        props = parse_show(self.sys.run(show, timeout=60)[1]) if comp in c["services"] else {}
        extra = unit_environment(props.get("Environment", ""))
        home = join(self.stage, "home")
        os.makedirs(home, exist_ok=True)
        env = {"PATH": os.environ.get("PATH", os.defpath), **extra, **self.env()}
        env.update(HOME=home, XDG_CACHE_HOME=home)  # keep library caches out of shared areas
        # The probe must never fetch a model.
        env.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
        env.update(PYTHONDONTWRITEBYTECODE="1", HF_HUB_DISABLE_TELEMETRY="1",
                   OTEL_SDK_DISABLED="true", LANGSMITH_TRACING="false")  # fmt: skip
        probe_args = dict(args["args"], mode="remote", storage=c["storage"],
                          code_dir=join(self.rel_dir, comp), model_dirs=c["models"])  # fmt: skip
        if comp == "worker":
            venv = c["venv"]
            libs = join(venv, "lib/python3.12/site-packages/nvidia/cublas/lib")
            env["LD_LIBRARY_PATH"] = ":".join(filter(None, [libs, env.get("LD_LIBRARY_PATH")]))
            self.sh([join(venv, "bin/python"), "-m", "pip", "check", "--disable-pip-version-check"],
                    "Worker runtime pip check", cwd=home, env=env)  # fmt: skip
        else:
            venv = join(self.rel_dir, "backend/.venv")
        program = args["probe"] + f"\nmain(json.loads({json.dumps(probe_args)!r}))\n"
        code, out = self.sys.run([join(venv, "bin/python"), "-W", "ignore", "-"], cwd=home,
                                 data=program, timeout=900, env=env)  # fmt: skip
        line = next((ln for ln in out.splitlines() if ln.startswith("DFPROBE ")), None)
        need(
            line,
            f"Runtime validation on {c['server']} crashed (exit {code}).",
            detail=scrub(out[-1500:], self.env()),
        )
        return {"results": json.loads(line[8:])}

    # ------------------------------------------------------------ selection and recovery

    def _select(self, history: list[str], current: str, provisioned: bool) -> None:
        write_json(
            self.state_path,
            {"managed_by": MARKER, "selected": current, "history": history,
             "provisioned": provisioned, "updated": now(), "by": self.sys.user()},
        )  # fmt: skip

    def _same_host_state(self, args: dict, release_dir: str) -> dict[str, dict]:
        facts = self.fingerprint()
        changed = [k for k, v in args["fingerprint"].items() if facts.get(k) != v]
        changed += sorted(set(args["unrelated"]) - set(self.unrelated()))
        need(not changed, "Shared resources changed during deployment: " + ", ".join(changed) + ".")
        services = self.services()
        for comp, before in args["services"].items():
            after = services.get(comp, {})
            need(
                before.get("fingerprint") == after.get("fingerprint"),
                f"The configuration of {before['unit']} changed during deployment.",
                "This tool does not edit services. Ask the administrator what changed, then retry.",
            )
        if "backend" in self.c["components"]:
            link = self.sys.readlink(join(release_dir, "backend/.env"))
            need(link == self.c["env"], "backend/.env does not link to the shared configuration.")
        return services

    def op_commit(self, args: dict) -> dict:
        """Verify the installed release and record it as the selected one."""
        self._need_lock()
        state = self.state()
        count = check_manifest(self.rel_dir)
        meta = read_release(self.rel_dir)
        actual = {"release_id": meta.get("release_id"),
                  "deployment_id": meta.get("deployment_id"),
                  "git_commit": meta.get("source", {}).get("git_commit"),
                  "contract": meta.get("compatibility", {}).get("digest")}  # fmt: skip
        wrong = [k for k, v in args["expected"].items() if actual.get(k) != v]
        need_checksum(not wrong, f"deployed metadata differs: {', '.join(wrong)}")
        services = self._same_host_state(args, self.rel_dir)
        current = self._current()
        if state.get("selected") != self.release:
            history = [*state.get("history", []), current] if current else []
            self._select(history, self.release, not self.ready())
        return {"files": count, "services": services, "previous": current}

    def op_rollback(self, args: dict) -> dict:
        """Reselect the previous release, restoring it from its backup when needed."""
        self._need_lock()
        state = self.state()
        history, current = state.get("history", []), state.get("selected", "")
        if current and current == args.get("target"):
            return {
                "previous": current,
                "restored": False,
                "warnings": [],
                "services": self.services(),
            }
        need(current == self._current() and history, "There is no earlier release to roll back to.")
        previous = history[-1]
        dest, saved = join(self.c["releases"], previous), self.backup_dir(previous)
        warnings, restored, aside = [], False, join(self.stage, "damaged")
        try:
            check_manifest(dest)
            if "backend" in self.c["components"]:
                need(self.sys.readlink(join(dest, "backend/.env")), "backend/.env is missing.")
        except (AgentError, OSError) as exc:
            need(
                os.path.isdir(saved),
                f"Release {previous} is missing or damaged and has no backup at {saved}.",
                "Recovery needs manual inspection.",
                getattr(exc, "detail", str(exc)),
            )
            check_manifest(saved, f"Inspect the backup at {saved}.")
            with temporary_tree(join(self.stage, "restore")) as tmp:
                copy_release(saved, tmp, link_wheels=True)
                check_manifest(tmp)
                if os.path.lexists(dest):
                    used = [
                        s["unit"] for s in self.services().values() if s.get("release") == previous
                    ]
                    need(
                        not used,
                        f"{dest} is damaged and {', '.join(used)} still references it.",
                        f"Ask an administrator to repair it. A verified backup is at {saved}.",
                    )
                    os.rename(dest, aside)
                os.rename(tmp, dest)
            try:
                if "backend" in self.c["components"]:
                    self._setup_backend(dest)
                warnings = self._grant(dest)
            except AgentError:
                shutil.rmtree(dest)
                if os.path.lexists(aside):
                    os.rename(aside, dest)
                raise
            restored = True
            if os.path.lexists(aside):
                kept = join(self.c["backups"], f".damaged-{previous}-{self.c['token']}")
                shutil.move(aside, kept)
                warnings.append(f"The damaged copy was moved to {kept}")
        services = self._same_host_state(args, dest) if restored else self.services()
        self._select(history[:-1], previous, state.get("provisioned", True))
        return {
            "previous": previous,
            "restored": restored,
            "warnings": warnings,
            "services": services,
        }

    def op_history(self, _args: dict) -> dict:
        """Return the recorded selection history."""
        return self.state()

    def op_cleanup(self, args: dict) -> dict:
        """Remove this run's staging area and, after a failure, what this run created."""
        committed = bool(self.release) and self.state().get("selected") == self.release
        if not self._owned():  # never started, or a retry of a cleanup that already ran
            return {"removed": "", "committed": committed}
        removed = ""
        failed = not args.get("success")
        made = join(self.stage, "created")
        created = json.loads(read(made))["paths"] if os.path.isfile(made) else []
        if failed and not committed:
            if os.path.isfile(join(self.stage, "installed")) and os.path.isdir(self.rel_dir):
                os.rename(self.rel_dir, join(self.stage, "withdrawn"))
                removed = self.rel_dir
        if os.path.isdir(self.stage):
            if self.c["keep_archives"] and args.get("success"):
                for name in os.listdir(self.stage):
                    if name.startswith("in-") and name.endswith(".tar.gz"):
                        os.replace(join(self.stage, name), join(self.c["incoming"], name[3:]))
            shutil.rmtree(self.stage)
        os.remove(self.lock)
        if failed and not committed:
            self._undo_created(created)
        return {"removed": removed, "committed": committed}


def extract(archive: str, top: str, dest: str, metadata: dict[str, bytes] | None) -> None:
    """Extract regular files only, never overwriting and never leaving ``dest``."""
    with tarfile.open(archive, "r|gz") as tar:
        for entry in tar:
            name = entry.name.rstrip("/")
            need(safe_relative(name) and within(name, top), f"Unsafe archive entry {name!r}.")
            if entry.isdir():
                continue
            need(entry.isreg(), f"Unsupported archive entry {name!r}.")
            rel = name[len(top) + 1 :]
            with tar.extractfile(entry) as src:
                if metadata is not None and rel in RELEASE_FILES:
                    metadata[rel] = src.read()
                    continue
                out = join(dest, rel)
                make_dirs(posixpath.dirname(out), dest)
                with os.fdopen(os.open(out, NEW_FILE, 0o600), "wb") as f:
                    shutil.copyfileobj(src, f, 1 << 20)
            os.chmod(out, 0o750 if entry.mode & 0o100 else 0o640)


def write_merged(tree: str, components: list[str], metas: dict, manifest: dict) -> None:
    """Write one RELEASE.json and manifest for a combined backend and frontend release."""
    merged = {k: v for k, v in metas[components[0]].items() if k not in ("component", "build")}
    merged["components"] = components
    merged["build"] = {}
    for comp, meta in metas.items():
        need_checksum(
            all(meta.get(k) == merged.get(k) for k in ("deployment_id", "source", "compatibility")),
            f"the {comp} metadata belongs to another release",
        )
        merged[comp] = meta.get(comp, {})
        merged["build"][comp] = meta.get("build", {})
    write_new(join(tree, "RELEASE.json"), json.dumps(merged, indent=2) + "\n")
    manifest["RELEASE.json"] = sha256(join(tree, "RELEASE.json"))
    write_new(
        join(tree, "MANIFEST.sha256"), "".join(f"{manifest[k]}  {k}\n" for k in sorted(manifest))
    )
    for name in RELEASE_FILES:
        os.chmod(join(tree, name), 0o640)


def dispatch(agent: Agent, op: str, args: dict) -> dict:
    """Run one operation and wrap its outcome for the client."""
    try:
        handler = getattr(agent, f"op_{op}", None)
        need(handler, f"Unknown operation {op!r}.")
        return {"ok": True, "data": handler(args)}
    except AgentError as exc:
        return {"ok": False, "error": str(exc), "action": exc.action, "detail": exc.detail,
                "kind": exc.kind}  # fmt: skip
    except OSError as exc:
        return {"ok": False, "error": f"File operation '{op}' failed on the server: {exc}.",
                "action": "Check permissions and free space on the server."}  # fmt: skip
    except Exception as exc:  # noqa: BLE001 - every failure must reach the client
        return {"ok": False, "error": f"Operation '{op}' failed on the server: "
                f"{type(exc).__name__}: {exc}."}  # fmt: skip


def agent_main(payload: dict) -> None:
    """Entry point called by the bootstrap command."""
    ctx, op = payload["ctx"], payload["op"]
    old = os.umask(0o027)
    try:
        agent = Agent(ctx)
        if op in MUTATING:
            # Finish a change even if SSH drops, and never interleave two changes.
            signal.signal(signal.SIGHUP, signal.SIG_IGN)
            signal.signal(signal.SIGPIPE, signal.SIG_IGN)
            # A directory that existed before any run gives every call the same lock.
            anchor = posixpath.dirname(ctx["root"])
            if os.access(anchor, os.R_OK):
                agent.sys.serialize(anchor)
        result = dispatch(agent, op, payload.get("args", {}))
    except AgentError as exc:
        result = {"ok": False, "error": str(exc)}
    finally:
        os.umask(old)
    try:
        print("\nDFAGENT " + json.dumps(result), flush=True)
    except OSError:
        os._exit(0)  # the client is gone
