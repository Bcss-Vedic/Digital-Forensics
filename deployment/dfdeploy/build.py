"""Independent builders for the backend, frontend and worker deliverables."""

from __future__ import annotations

import ast
import io
import json
import os
import re
import secrets
import shlex
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from datetime import UTC, datetime
from pathlib import Path

from . import package
from .config import AUTO, DEPLOY_DIR, BuildConfig, DeployConfig, LocalConfig, missing_error
from .contract import build_contract, celery_tasks, messaging_packages, settings_defaults
from .errors import BuildError, CompatibilityError, ConfigError, PackageError
from .paths import to_wsl_path
from .reporting import Reporter, human_size, human_time
from .versioning import Release, Snapshot, write_snapshot

KIT = DEPLOY_DIR / "buildkit"
HERE = Path(__file__).resolve().parent
FRONTEND_FLAGS = [
    "--mode",
    "production",
    "--outDir",
    "dist",
    "--emptyOutDir",
    "--minify",
    "esbuild",
]
WORKER_ROOTS = [
    "app.workers.celery_app",
    "app.workers.ingestion_tasks",
    "app.workers.multimodal_tasks",
]
# Executable setting -> (command found by 'auto', display name)
TOOLS = {
    "python_executable": ("self", "Python"),
    "node_executable": ("node", "Node.js"),
    "npm_executable": ("npm.cmd" if os.name == "nt" else "npm", "npm"),
    "git_executable": ("git", "Git"),
}
INDEX = "ARTIFACTS.json"


def executable(local: LocalConfig, key: str) -> str:
    """Resolve a [local] executable. Only 'auto' searches PATH for its conventional name."""
    conventional, label = TOOLS[key]
    value = getattr(local, key)
    if not value:
        raise missing_error([f"local.{key}"])
    if value == AUTO:
        value = sys.executable if conventional == "self" else conventional
    found = shutil.which(value)
    if not found:
        raise ConfigError(
            f"{label} was not found.",
            f"Verify the configured executable path (local.{key} = '{value}').",
        )
    return found


REQUIRED_INPUTS = {
    "backend": ("backend/requirements.txt", "backend/app/core/config.py"),
    "frontend": ("frontend/package.json", "frontend/package-lock.json", "frontend/index.html",
                 "deploy/serve_frontend.py"),
    "worker": ("backend/app/core/config.py",
               *(f"backend/{r.replace('.', '/')}.py" for r in WORKER_ROOTS)),
}  # fmt: skip


def require_inputs(snap: Snapshot, components: tuple[str, ...], origin: str) -> None:
    """Fail before any work starts when the commit lacks a file that a component needs."""
    missing = sorted({f for c in components for f in REQUIRED_INPUTS[c] if f not in snap.files})
    if missing:
        raise BuildError(
            f"{origin} is missing required build inputs.",
            "Merge these files. Local copies are never used. Nothing was deployed.",
            "\n".join(missing),
        )


def release_contract(snap: Snapshot) -> dict:
    """Derive the backend/worker contract for a commit and the pinned messaging libraries."""
    pins = [(KIT / f).read_text(encoding="utf-8")
            for f in ("backend/server-a-freeze.txt", "worker/requirements.lock")]  # fmt: skip
    return build_contract(snap.files, messaging_packages(*pins))


def _kill(p: subprocess.Popen) -> None:
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
        else:
            os.killpg(p.pid, signal.SIGKILL)
    except OSError:
        p.kill()


def run_cmd(
    cmd: list, what: str, rep: Reporter, *, cwd=None, env=None, timeout=7200, on_line=None
) -> str:
    """Run a local command without a shell, log its output and return the tail."""
    rep.debug("$ " + " ".join(map(str, cmd)))
    tail: deque[str] = deque(maxlen=40)
    kw = (
        {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
        if os.name == "nt"
        else {"start_new_session": True}
    )
    try:
        p = subprocess.Popen(
            [str(c) for c in cmd],
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            **kw,
        )
    except OSError as exc:
        raise BuildError(f"{what}: cannot start {cmd[0]}: {exc}") from None
    expired = threading.Event()

    def expire():
        expired.set()
        _kill(p)

    timer = threading.Timer(timeout, expire)
    timer.start()
    try:
        for raw in p.stdout:
            line = raw.replace(b"\0", b"").decode("utf-8", "replace").rstrip()
            line = re.sub(r"\x1b\[[0-9;]*m", "", line)
            if on_line and on_line(line):
                continue
            if line:
                tail.append(line)
                rep.debug(line, step=what)
        code = p.wait()
    except BaseException:
        _kill(p)
        raise
    finally:
        timer.cancel()
        p.stdout.close()
    if expired.is_set():
        raise BuildError(
            f"{what} timed out after {timeout}s.",
            "Check the build environment or raise build.timeout_seconds.",
        )
    if code != 0:
        raise BuildError(f"{what} failed (exit {code}).", detail="\n".join(tail))
    return "\n".join(tail)


def remove_tree(path: Path) -> None:
    """Delete a temporary build directory, including read-only files."""

    def onerr(fn, p, _):
        os.chmod(p, stat.S_IWRITE)
        fn(p)

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=onerr)
    else:
        shutil.rmtree(path, onerror=onerr)


def write_lf(src: Path, dst: Path) -> None:
    """Copy a text file with Unix line endings."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(src.read_bytes().replace(b"\r\n", b"\n"))


def find_tasks(app_dir: Path, modules: list[str]) -> list[str]:
    """Collect the Celery task names declared by the staged modules."""
    tasks = set()
    for m in modules:
        base = app_dir.parent / Path(*m.split("."))
        f = base.with_suffix(".py") if base.with_suffix(".py").is_file() else base / "__init__.py"
        tasks |= set(celery_tasks(f.read_bytes(), m))
    if not tasks:
        raise BuildError("No named Celery tasks found in the staged sources")
    return sorted(tasks)


def runtime_models(files: dict, modules: list[str]) -> dict:
    """Describe the local models that the compiled modules load at runtime.

    Only names are recorded. The weights stay on the servers and are never part of an artifact.
    """
    models: dict = {}
    defaults = settings_defaults(files)
    if "app.services.ai.embedding_service" in modules and "embedding_model" in defaults:
        models["embedding"] = {"setting": "EMBEDDING_MODEL", "default": defaults["embedding_model"]}
    audio = files.get("backend/app/agents/audio_agent/agent.py")
    if audio and "app.agents.audio_agent.agent" in modules:
        for node in ast.walk(ast.parse(audio)):
            if (isinstance(node, ast.Call) and getattr(node.func, "id", "") == "WhisperModel"
                    and node.args and isinstance(node.args[0], ast.Constant)):  # fmt: skip
                models["whisper"] = {"setting": "HF_HOME", "name": str(node.args[0].value)}
    return models


class LinuxRunner:
    """Runs the build kit natively, in WSL or in Docker."""

    def __init__(self, cfg: BuildConfig, rep: Reporter):
        self.cfg, self.rep = cfg, rep
        self.kind = cfg.runner

    def describe(self) -> str:
        """Human-readable name of the build environment."""
        return {
            "native": "native Linux",
            "wsl": f"WSL {self.cfg.wsl_distro}",
            "docker": f"Docker image {self.cfg.docker_image}",
        }.get(self.kind, "unknown")

    def _wsl(self) -> list[str]:
        if not shutil.which("wsl"):
            raise BuildError(
                "WSL was not found.", "Install WSL or change build.runner in deploy_config.toml."
            )
        return ["wsl", "-d", self.cfg.wsl_distro, "-u", self.cfg.wsl_user, "--cd", "~", "--exec"]

    def _map(self, path: Path) -> str:
        return to_wsl_path(str(path), self.cfg.wsl_mount_root) if self.kind == "wsl" else str(path)

    def command(
        self, script: Path, args: list[str], mounts: dict[str, tuple[Path, str]] | None = None
    ) -> list[str]:
        """Build the command for a kit script. Mounts map a placeholder to (host dir, mode)."""
        mounts, c = mounts or {}, self.cfg
        if self.kind == "docker":
            if not shutil.which("docker"):
                raise BuildError(
                    "Docker was not found.",
                    "Install Docker or change build.runner in deploy_config.toml.",
                )
            root, cache = c.docker_mount_root, c.docker_cache_dir
            inner_script = f"{root}/kit/{Path(script).name}"
            cmd = [
                "docker",
                "run",
                "--rm",
                "--platform",
                "linux/amd64",
                "-e",
                f"CCACHE_DIR={cache}/ccache",
                "-v",
                f"{c.docker_volume}:{cache}",
                "-v",
                f"{Path(script).parent}:{root}/kit:ro",
            ]
            sub = {}
            for i, (ph, (host, mode)) in enumerate(mounts.items()):
                sub[ph] = f"{root}/m{i}"
                cmd += ["-v", f"{host}:{sub[ph]}:{mode}"]
            inner = [self._sub(a, sub) for a in args]
            rw = [sub[ph] for ph, (_, mode) in mounts.items() if mode == "rw"]
            if os.name != "nt" and rw:
                own = "".join(f"; chown -R {os.getuid()}:{os.getgid()} {d}" for d in rw)
                return cmd + [
                    c.docker_image,
                    "sh",
                    "-c",
                    f'"$0" "$@"; rc=$?{own}; exit $rc',
                    c.linux_python,
                    inner_script,
                    *inner,
                ]
            return cmd + [c.docker_image, c.linux_python, inner_script, *inner]
        if self.kind not in ("native", "wsl"):
            raise missing_error(["build.runner"])
        sub = {ph: self._map(host) for ph, (host, _) in mounts.items()}
        argv = [self._map(script), *[self._sub(a, sub) for a in args]]
        if self.kind == "native":
            return [c.linux_python, *argv]
        return self._wsl() + [c.linux_python, *argv]

    @staticmethod
    def _sub(a: str, sub: dict[str, str]) -> str:
        for k, v in sub.items():
            if a.startswith(k):
                return v + a[len(k) :]
        return a

    def shell(self, script: str, host_dir: Path) -> list[str]:
        """Run a POSIX shell snippet with $0 = host_dir inside the environment."""
        if self.kind == "native":
            return ["bash", "-c", script, str(host_dir)]
        if self.kind == "wsl":
            return self._wsl() + ["bash", "-c", script, self._map(host_dir)]
        raise BuildError("build.frontend_in_linux needs build.runner = 'native' or 'wsl'.")

    def job_common(self) -> dict:
        """Settings shared by every kit job."""
        c = self.cfg
        return {
            "python": c.linux_python,
            "worker_python": c.worker_linux_python,
            "nuitka_version": c.nuitka_version,
            "max_glibc": c.max_glibc,
            "work_dir": c.linux_work_dir,
            "wheelhouse": c.wheelhouse,
            "extra_wheelhouses": c.extra_wheelhouses,
            "jobs": c.nuitka_jobs,
            "extra_args": c.nuitka_extra_args,
            "gzip_level": c.gzip_level,
        }

    def execute(self, cmd: list[str], what: str) -> dict:
        """Run a kit job, relay its progress and return its result."""
        state = {}

        def on_line(line):
            if not line.startswith("@@"):
                return False
            kind, _, text = line[2:].partition(" ")
            if kind == "STEP":
                self.rep.info(text)
            elif kind == "CHECK":
                r = json.loads(text)
                (self.rep.success if r["ok"] else self.rep.failed)(f"{r['name']}: {r['detail']}")
            elif kind in ("RESULT", "ERROR"):
                state[kind] = json.loads(text)
            else:
                (self.rep.info if kind == "NUITKA" else self.rep.debug)(text)
            return True

        try:
            with self.rep.heartbeat(what):
                run_cmd(cmd, what, self.rep, timeout=self.cfg.timeout_seconds, on_line=on_line)
        except BuildError as exc:
            if "ERROR" in state:
                exc.detail = state["ERROR"]
            raise
        if "RESULT" not in state:
            raise BuildError(f"{what}: the build environment ended without a result.")
        return state["RESULT"]

    def preflight(self) -> dict:
        """Check that the build environment can compile."""
        try:
            return self._preflight()
        except BuildError as exc:
            raise BuildError(
                f"The build environment ({self.describe()}) is not ready: {exc.message}",
                (
                    exc.action
                    if exc.action != BuildError.default_action
                    else "Check the [build] section of deploy_config.toml. See the build setup in deployment/README.md."
                ),
                exc.detail,
            ) from None

    def _preflight(self) -> dict:
        return self.execute(
            self.command(KIT / "linux_build.py", ["preflight", json.dumps(self.job_common())]),
            "Build environment check",
        )


class Npm:
    """Locates npm. On Windows, runs npm's JS entry point directly to avoid cmd.exe quoting."""

    def __init__(self, local: LocalConfig):
        self.node = str(executable(local, "node_executable"))
        npm = Path(executable(local, "npm_executable"))
        self.env = dict(os.environ)
        # Variables of the developer's shell must not leak into the release.
        for k in [k for k in self.env if k.upper().startswith("VITE_")]:
            del self.env[k]
        for k in ("NODE_ENV", "NODE_OPTIONS", "NODE_PATH"):
            self.env.pop(k, None)
        self.env["PATH"] = str(Path(self.node).parent) + os.pathsep + self.env.get("PATH", "")
        self.env.update(NO_UPDATE_NOTIFIER="1", npm_config_update_notifier="false", CI="1")
        cli = npm.parent / "node_modules" / "npm" / "bin"
        if os.name == "nt" and (cli / "npm-cli.js").is_file():
            self.npm = [self.node, str(cli / "npm-cli.js")]
        else:
            self.npm = [str(npm)]


def base_meta(rel: Release, top: str, comp: str, contract: dict) -> dict:
    """RELEASE.json fields common to all components."""
    return {
        "release_id": top,
        "deployment_id": rel.release_id,
        "component": comp,
        "channel": rel.channel,
        "app_version": rel.app_version,
        "source_date": datetime.fromtimestamp(rel.epoch, UTC).isoformat(),
        "source": {
            "git_commit": rel.git_commit,
            "git_branch": rel.git_branch,
            "snapshot_sha256": rel.snapshot_sha256,
            "includes_uncommitted_changes": rel.local,
        },
        "target": {"os": "Ubuntu 24.04", "arch": "x86_64", "python": "3.12"},
        "compatibility": contract,
    }


class Builder:
    """Builds and publishes component archives from an isolated source snapshot."""

    def __init__(self, cfg: DeployConfig, rep: Reporter, release: Release, snapshot: Snapshot,
                 contract: dict, runner: LinuxRunner | None = None, run=run_cmd):  # fmt: skip
        self.cfg, self.rep, self.rel, self.snap = cfg, rep, release, snapshot
        self.contract = contract
        self.runner = runner or LinuxRunner(cfg.build, rep)
        self.run = run
        self.work: Path | None = None
        # Every run writes to its own folder, so earlier artifacts are neither used nor replaced.
        stamp = f"{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}-{secrets.token_hex(3)}"
        self.out = Path(cfg.local.output_dir) / release.release_id / stamp
        self.inspected: dict = {}
        self.created: list[str] = []

    def __enter__(self) -> Builder:
        tmp = Path(self.cfg.local.temp_dir)
        tmp.mkdir(parents=True, exist_ok=True)
        free, required = shutil.disk_usage(tmp).free, self.cfg.local.min_free_mb << 20
        if free < required:
            raise BuildError(
                f"Insufficient local disk space in {tmp}. Required: {human_size(required)}. "
                f"Available: {human_size(free)}.",
                "Free space, or change local.temp_dir or local.min_free_mb.",
            )
        self.work = Path(tempfile.mkdtemp(prefix="build-", dir=tmp))
        self.src = self.work / "src"
        write_snapshot(self.snap, self.src)
        return self

    def __exit__(self, *exc) -> None:
        if exc and exc[0] is not None:
            self._discard()
        if self.cfg.local.keep_temp:
            self.rep.info(f"Temporary build directory kept at {self.work}")
        else:
            try:
                remove_tree(self.work)
            except OSError as e:
                self.rep.warning(f"Could not remove temporary directory {self.work}: {e}")

    def _discard(self) -> None:
        """Withdraw artifacts completed earlier in a run that then failed."""
        if not self.created:
            return
        remove_tree(self.out)
        if not any(self.out.parent.iterdir()):
            self.out.parent.rmdir()
        self.rep.info("Discarded incomplete build output: " + ", ".join(self.created))
        self.created = []

    def _meta(self, comp: str) -> dict:
        return base_meta(self.rel, self.top(comp), comp, self.contract)

    def artifact_path(self, comp: str) -> Path:
        """Final location of a component archive."""
        return self.out / f"{self.rel.release_id}-{comp}.tar.gz"

    def top(self, comp: str) -> str:
        """Name of the directory inside the archive."""
        return (
            self.rel.worker_id(self.cfg.release.worker_prefix)
            if comp == "worker"
            else self.rel.release_id
        )

    def build(self, comp: str) -> dict:
        """Build, validate and publish one component. Returns what deployment needs from it."""
        start = time.monotonic()
        require_inputs(self.snap, (comp,), self.rel.git_branch)
        dest = self.artifact_path(comp)
        idx = self.out / INDEX
        stage_out = self.work / "out"
        stage_out.mkdir(exist_ok=True)
        tmp = stage_out / dest.name
        failure = f"The {comp} build failed."
        try:
            getattr(self, f"_build_{comp}")(tmp)
        except BuildError as exc:
            if exc.detail.startswith("Nuitka"):
                failure, detail = f"Nuitka {comp} compilation failed.", exc.detail
            else:
                detail = f"{exc.message}\n{exc.detail}".strip()
            custom = exc.action != BuildError.default_action
            raise BuildError(
                failure, exc.action if custom else "See the detailed build log.", detail
            ) from None
        except (KeyError, ValueError, SyntaxError, OSError) as exc:
            raise BuildError(
                failure, "See the detailed build log.", f"{type(exc).__name__}: {exc}"
            ) from None
        try:
            info = package.inspect_archive(tmp, comp, self.top(comp))
        except package.InvalidPackageError as exc:
            raise PackageError(f"The {comp} package failed validation.", detail=str(exc)) from None
        self.out.mkdir(parents=True, exist_ok=True)
        digest, size = package.sha256_file(tmp), tmp.stat().st_size
        part = dest.with_name(dest.name + ".partial")
        shutil.move(str(tmp), part)
        os.replace(part, dest)
        self.created.append(comp)
        dest.with_name(dest.name + ".sha256").write_bytes(f"{digest}  {dest.name}\n".encode())
        entry = {"file": dest.name, "sha256": digest, "size": size, "top": self.top(comp)}
        index = (
            json.loads(idx.read_text())
            if idx.exists()
            else {"release": self.rel.to_dict(), "compatibility": self.contract["digest"]}
        )
        index.setdefault("components", {})[comp] = entry
        idx.write_text(json.dumps(index, indent=2) + "\n")
        self.rep.success(f"{comp} artifact {dest}", artifact=str(dest), sha256=digest, size=size)
        self.rep.info(
            f"{human_size(size)}  sha256 {digest}  built in {human_time(time.monotonic() - start)}"
        )
        return dict(info, **entry, path=dest)

    # ---------- compiled components ----------
    def _py(self) -> str:
        return executable(self.cfg.local, "python_executable")

    def _compile(self, comp: str, jobdir: Path, meta: dict, **extra) -> None:
        stage = jobdir / "stage"
        modules = (stage / "modules.txt").read_text().split()
        job = dict(
            self.runner.job_common(),
            component=comp,
            top=self.top(comp),
            epoch=self.rel.epoch,
            meta=meta,
            tasks=find_tasks(stage / "app", modules),
            keep=self.cfg.local.keep_temp,
            **extra,
        )
        meta[comp].update(tasks=job["tasks"], modules=modules,
                          runtime_models=runtime_models(self.snap.files, modules))  # fmt: skip
        shutil.copyfile(HERE / "package.py", jobdir / "package.py")
        shutil.copyfile(HERE / "probe.py", jobdir / "probe.py")
        jobtar = self.work / f"{comp}-job.tar"
        with tarfile.open(jobtar, "w") as t:
            data = json.dumps(job).encode()
            info = tarfile.TarInfo("job.json")
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
            for child in sorted(jobdir.iterdir()):
                t.add(child, arcname=child.name)
        dest = self.work / "out" / self.artifact_path(comp).name
        cmd = self.runner.command(
            KIT / "linux_build.py",
            ["build", f"@J/{jobtar.name}", f"@O/{dest.name}"],
            {"@J": (self.work, "ro"), "@O": (dest.parent, "rw")},
        )
        self.runner.execute(cmd, f"{comp} Linux build")

    def _build_backend(self, _dest: Path) -> None:
        job, kit = self.work / "backend", KIT / "backend"
        (job / "pkg" / "backend").mkdir(parents=True)
        (job / "stage").mkdir()
        self.rep.info(
            "Staging backend sources (placeholder credentials removed, migrations embedded)"
        )
        mig = job / "pkg" / "backend" / "MIGRATIONS.json"
        self.run(
            [self._py(), "-B", kit / "stage.py", self.src, job / "stage", kit / "overlay", mig],
            "Backend staging",
            self.rep,
        )
        head = json.loads(mig.read_text())["head"]
        for f in ("lock.py", "server-a-freeze.txt", "encoder-pins.txt"):
            write_lf(kit / f, job / "kit" / f)
        shutil.copyfile(self.src / "backend" / "requirements.txt", job / "requirements.txt")
        meta = self._meta("backend")
        meta["backend"] = {
            "artifact": f"backend/{package.SO_NAME}",
            "entrypoint": "app.main:app",
            "celery_app": "app.workers.celery_app.celery_app",
            "migration_runner": "app.migrate",
            "migration_head": head,
            "required_environment": ["SECRET_KEY", "DATABASE_URL"],
        }
        self._compile("backend", job, meta, migration_head=head)

    def _build_worker(self, _dest: Path) -> None:
        job, kit = self.work / "worker", KIT / "worker"
        pkg = job / "pkg"
        (pkg / "worker").mkdir(parents=True)
        (job / "stage").mkdir()
        self.rep.info("Staging worker import closure")
        self.run(
            [self._py(), "-B", kit / "stage_worker.py", self.src, job / "stage"],
            "Worker staging",
            self.rep,
        )
        for f in ("modules.txt", "excluded.txt", "external.txt"):
            write_lf(job / "stage" / f, job / "stage" / f)
        external = set((job / "stage" / "external.txt").read_text().split())
        new = external - set((kit / "external-modules.txt").read_text().split())
        if new:
            raise BuildError(
                f"Worker imports new third-party modules {sorted(new)}.",
                "Update deployment/buildkit/worker/requirements.lock and external-modules.txt.",
            )
        self.rep.info(
            f"{len((job / 'stage' / 'excluded.txt').read_text().split())} non-worker modules excluded"
        )
        shutil.copyfile(job / "stage" / "modules.txt", pkg / "MODULES.txt")
        write_lf(kit / "requirements.lock", pkg / "requirements.lock")
        queue = self.contract["celery"]["queue"]
        absent = set(self.contract["worker_tasks"].values()) - set(
            (pkg / "MODULES.txt").read_text().split()
        )
        if absent:
            raise CompatibilityError(
                f"The worker build lacks task modules: {', '.join(sorted(absent))}."
            )
        launcher = pkg / "bin" / "run-worker.sh"
        write_lf(kit / "files" / "run-worker.sh", launcher)
        launcher.write_bytes(
            launcher.read_bytes()
            .replace(b"@DEFAULT_QUEUE@", queue.encode())
            .replace(b"@WORKER_NAME@", self.cfg.release.worker_prefix.encode())
        )
        write_lf(kit / "files" / "INSTALL.md", pkg / "deploy" / "INSTALL.md")
        if (self.src / "backend" / "requirements-worker.txt").exists():
            shutil.copyfile(
                self.src / "backend" / "requirements-worker.txt", job / "requirements-worker.txt"
            )
        meta = self._meta("worker")
        meta["worker"] = {
            "artifact": f"worker/{package.SO_NAME}",
            "celery_app": "app.workers.celery_app.celery_app",
            "queue": queue,
            "launcher": "bin/run-worker.sh",
            "default_concurrency": 1,
            "compiled_modules": len((pkg / "MODULES.txt").read_text().split()),
        }
        lock = package.parse_lock((pkg / "requirements.lock").read_text())
        needs_gpu = any(n.startswith("nvidia-") for n in lock)
        # ffmpeg is invoked by the media agents; CUDA needs follow from the locked wheels.
        meta["worker"]["system_requirements"] = ["ffmpeg"] + (
            ["NVIDIA driver"] if needs_gpu else []
        )
        self._compile("worker", job, meta)

    # ---------- frontend ----------
    def _build_frontend(self, dest: Path) -> None:
        b, fe = self.cfg.build, self.work / "frontend"
        shutil.copytree(self.src / "frontend", fe)
        script = json.loads((fe / "package.json").read_text()).get("scripts", {}).get("build", "")
        if not script:
            raise BuildError("frontend/package.json has no build script")
        plain = script.split() == ["tsc", "-b", "&&", "vite", "build"]
        steps = [(["ci", "--no-audit", "--no-fund", "--ignore-scripts"], "npm ci")]
        steps.append(
            (
                ["run", "build", "--", *FRONTEND_FLAGS] if plain else ["run", "build"],
                "npm run build",
            )
        )

        if b.frontend_in_linux:
            pre = 'cd "$0" && unset NODE_ENV NODE_OPTIONS NODE_PATH ${!VITE_@} && '
            pre += f'export PATH={shlex.quote(b.linux_node_dir)}:"$PATH" && '
            pre += "".join(f"export {k}={shlex.quote(v)} && " for k, v in b.frontend_env.items())
            ver = self.run(
                self.runner.shell(
                    pre
                    + shlex.join([f"{b.linux_node_dir}/node", "--version"])
                    + " && "
                    + shlex.join([f"{b.linux_node_dir}/npm", "--version"]),
                    fe,
                ),
                "Node check",
                self.rep,
            ).split()
            for args, what in steps:
                self.rep.info(f"Running {what}")
                self.run(
                    self.runner.shell(pre + shlex.join([f"{b.linux_node_dir}/npm", *args]), fe),
                    what,
                    self.rep,
                    timeout=b.timeout_seconds,
                )
        else:
            npm = Npm(self.cfg.local)
            npm.env.update(b.frontend_env)
            ver = [
                self.run([npm.node, "--version"], "node --version", self.rep),
                self.run([*npm.npm, "--version"], "npm --version", self.rep, cwd=fe, env=npm.env),
            ]
            for args, what in steps:
                self.rep.info(f"Running {what} (Node {ver[0]})")
                with self.rep.heartbeat(what):
                    self.run(
                        [*npm.npm, *args],
                        what,
                        self.rep,
                        cwd=fe,
                        env=npm.env,
                        timeout=b.timeout_seconds,
                    )

        dist = fe / "dist"
        if not (dist / "index.html").is_file():
            raise BuildError("npm build did not produce dist/index.html")
        html = (dist / "index.html").read_text(encoding="utf-8")
        for ref in re.findall(r"""(?:src|href)=["'](/assets/[^"']+)["']""", html):
            if not (dist / ref.lstrip("/")).is_file():
                raise BuildError(f"index.html references missing asset {ref}")
        pkg = self.work / "frontend-pkg"
        shutil.copytree(dist, pkg / "frontend" / "dist")
        shutil.copyfile(
            self.src / "deploy" / "serve_frontend.py", pkg / "frontend" / "serve_frontend.py"
        )
        self._smoke_frontend(pkg / "frontend")

        def pkgver(n):
            p = fe / "node_modules" / n / "package.json"
            return json.loads(p.read_text()).get("version", "") if p.exists() else ""

        meta = self._meta("frontend")
        meta["frontend"] = {"dist": "frontend/dist", "server": "frontend/serve_frontend.py"}
        meta["build"] = {
            "node": ver[0],
            "npm": ver[-1],
            "vite": pkgver("vite"),
            "typescript": pkgver("typescript"),
        }
        (pkg / "RELEASE.json").write_bytes((json.dumps(meta, indent=2) + "\n").encode())
        package.write_manifest(pkg)
        self.rep.success(f"Package valid ({package.validate_dir(pkg, 'frontend')} files)")
        package.create_archive(pkg, self.top("frontend"), dest, self.rel.epoch, b.gzip_level)

    def _smoke_frontend(self, root: Path) -> None:
        # Ephemeral loopback port chosen by the OS for an isolated local smoke test.
        host = socket.gethostbyname("localhost")
        with socket.socket() as s:
            s.bind((host, 0))
            port = s.getsockname()[1]
        p = subprocess.Popen(
            [
                self._py(),
                "-B",
                "serve_frontend.py",
                "--dist",
                "dist",
                "--host",
                host,
                "--port",
                str(port),
                "--backend-host",
                host,
                "--backend-port",
                "0",
            ],
            cwd=root,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            for _ in range(50):
                if p.poll() is not None:
                    raise BuildError("serve_frontend.py exited during the local smoke test")
                try:
                    with opener.open(f"http://{host}:{port}/", timeout=2) as r:
                        if r.read() != (root / "dist" / "index.html").read_bytes():
                            raise BuildError("serve_frontend.py served unexpected content")
                    self.rep.success("serve_frontend.py serves the production build")
                    return
                except (urllib.error.URLError, OSError):
                    time.sleep(0.2)
            raise BuildError("serve_frontend.py did not respond during the local smoke test")
        finally:
            p.kill()
            p.wait()
