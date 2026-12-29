"""Runs inside the Linux x86_64 build environment (native, WSL or Docker).

Reproduces the compile, lock and validation steps of release-candidate/build/build.sh and
worker-release/build/build_worker.sh. Progress and results are reported as '@@' lines.
"""

import json
import os
import platform
import re
import secrets
import shutil
import subprocess
import sys
import tarfile
import tempfile
import traceback
import xml.etree.ElementTree as ET
from pathlib import Path

NUITKA_ARGS = [
    "--mode=package",
    "--include-package=app",
    "--no-pyi-file",
    "--python-flag=no_docstrings",
    "--remove-output",
    "--output-dir=out",
    "app",
]


class BuildFailureError(Exception):
    """An expected build failure."""


def emit(kind, text):
    """Send one protocol line to the client."""
    print(f"@@{kind} {text}", flush=True)


def run(cmd, what, cwd=None, env=None):
    """Run a build command and relay its output."""
    emit("LOG", "$ " + " ".join(map(str, cmd)))
    tail = []
    try:
        p = subprocess.Popen(
            [str(c) for c in cmd],
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
        )
    except OSError as exc:
        raise BuildFailureError(f"{what}: cannot run {cmd[0]}: {exc}") from exc
    for line in p.stdout:
        line = line.rstrip()
        tail = (tail + [line])[-40:]
        emit("NUITKA" if line.startswith("Nuitka") else "LOG", line)
    if p.wait() != 0:
        raise BuildFailureError(f"{what} failed (exit {p.returncode}):\n" + "\n".join(tail))
    return "\n".join(tail)


def out(cmd):
    """First output line of an informational command."""
    try:
        return (
            subprocess.run(cmd, capture_output=True, text=True, check=True)
            .stdout.strip()
            .splitlines()[0]
        )
    except (OSError, subprocess.CalledProcessError, IndexError):
        return "unknown"


INFO = (
    "import json,sys,platform,importlib.metadata as m\n"
    "try: n=m.version('Nuitka')\n"
    "except Exception: n=''\n"
    "print(json.dumps([platform.python_version(),list(sys.version_info[:2]),platform.machine(),n]))"
)


def configured(job, key, setting):
    """Return a required job setting."""
    if not job.get(key):
        raise BuildFailureError(f"build.{setting} is not set in deploy_config.toml")
    return job[key]


def find_python(py, setting="linux_python"):
    """Check that a configured interpreter is executable."""
    if not py or not os.access(py, os.X_OK):
        raise BuildFailureError(
            f"Linux build interpreter not found: {py or '(unset)'}. Check build.{setting} in deploy_config.toml"
        )
    return py


def _version(text):
    return tuple(int(x) for x in text.split("."))


def preflight(job):
    """Check the compiler toolchain and describe it."""
    if sys.platform != "linux" or platform.machine() != "x86_64":
        raise BuildFailureError("Nuitka builds need an x86_64 Linux environment")
    if not shutil.which("gcc"):
        raise BuildFailureError("gcc is not installed in the build environment")
    py = find_python(configured(job, "python", "linux_python"))
    r = subprocess.run([py, "-c", INFO], capture_output=True, text=True)
    if r.returncode:
        raise BuildFailureError(f"Cannot run {py}: {r.stderr.strip()[-300:]}")
    ver, minor, _, nuitka = json.loads(r.stdout)
    if minor != [3, 12]:
        raise BuildFailureError(f"{py} is Python {ver}; 3.12 is required")
    if not nuitka:
        raise BuildFailureError(f"Nuitka is not installed in {py}")
    if job["nuitka_version"] and nuitka != job["nuitka_version"]:
        raise BuildFailureError(
            f"Nuitka {nuitka} found; {job['nuitka_version']} is pinned by build.nuitka_version"
        )
    glibc = platform.libc_ver()[1]
    if job["max_glibc"] and (not glibc or _version(glibc) > _version(job["max_glibc"])):
        raise BuildFailureError(
            f"Build glibc {glibc or '?'} is newer than the servers' {job['max_glibc']}; use the Docker runner"
        )
    return {
        "python_path": py,
        "python": ver,
        "nuitka": nuitka,
        "glibc": glibc,
        "gcc": out(["gcc", "-dumpfullversion"]),
        "os": platform.freedesktop_os_release().get("PRETTY_NAME", "Linux"),
    }


def wheels(job, src, work, dest, py, env, pkgmod):
    """Collect the backend's runtime wheels and write a hashed lock file."""
    from packaging.utils import canonicalize_name, parse_wheel_filename
    from packaging.version import Version

    kit = src / "kit"
    emit("STEP", "Resolving runtime dependencies")
    pins = work / "runtime.pins"
    run(
        [
            py,
            kit / "lock.py",
            src / "requirements.txt",
            kit / "server-a-freeze.txt",
            pins,
            kit / "encoder-pins.txt",
        ],
        "Dependency lock (update deployment/buildkit/backend pin files if a dependency was added)",
        env=env,
    )
    wanted = [tuple(line.split("==")) for line in pins.read_text().splitlines() if line.strip()]
    house = Path(configured(job, "wheelhouse", "wheelhouse"))
    house.mkdir(parents=True, exist_ok=True)
    houses = [house] + [Path(h) for h in job["extra_wheelhouses"]]
    for h in houses[1:]:
        if not h.is_dir():
            raise BuildFailureError(f"build.extra_wheelhouses entry not found: {h}")

    def index():
        found = {}
        for h in reversed(houses):
            for w in sorted(h.glob("*.whl")):
                name, ver, *_ = parse_wheel_filename(w.name)
                found[(name, ver)] = w
        return found

    found = index()
    missing = [f"{n}=={v}" for n, v in wanted if (canonicalize_name(n), Version(v)) not in found]
    if missing:
        emit("STEP", f"Downloading {len(missing)} runtime wheels")
        need = work / "missing.pins"
        need.write_text("\n".join(missing) + "\n")
        run(
            [
                py,
                "-m",
                "pip",
                "download",
                "--disable-pip-version-check",
                "--no-deps",
                "--only-binary=:all:",
                "-r",
                need,
                "-d",
                house,
            ],
            "Wheel download",
            env=env,
        )
        found = index()
    emit("STEP", f"Collecting {len(wanted)} runtime wheels")
    (dest / "wheels").mkdir(parents=True)
    lines = [
        "# Generated runtime lockfile. Install with: pip install --no-index --find-links wheels --require-hashes -r requirements.lock"
    ]
    for n, v in wanted:
        w = found[(canonicalize_name(n), Version(v))]
        target = dest / "wheels" / w.name
        try:
            os.link(w, target)
        except OSError:
            shutil.copyfile(w, target)
        lines.append(f"{n}=={v} \\\n    --hash=sha256:{pkgmod.sha256_file(target)}")
    (dest / "requirements.lock").write_text("\n".join(lines) + "\n")
    return len(wanted)


def worker_lock(src):
    """Check worker requirements against the pinned lock."""
    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name

    lock = (src / "pkg" / "requirements.lock").read_text()
    pins = {
        canonicalize_name(n): v
        for n, v in re.findall(r"^([A-Za-z0-9_.\-]+)==([^\s\\;]+)", lock, re.M)
    }
    req = src / "requirements-worker.txt"
    for line in req.read_text().splitlines() if req.exists() else []:
        line = line.split("#")[0].strip()
        if not line or line.startswith("-r"):
            continue
        r = Requirement(line)
        v = pins.get(canonicalize_name(r.name))
        if v is None or not r.specifier.contains(v, prereleases=True):
            raise BuildFailureError(
                f"Worker requirement '{line}' is not satisfied by deployment/buildkit/worker/requirements.lock"
            )
    return len(pins)


def check_report(report, expected):
    """Confirm that Nuitka compiled exactly the expected modules."""
    root = ET.parse(report).getroot()  # noqa: S314 - report written by our own Nuitka run
    mods = {m.get("name"): m.get("kind") for m in root.iter("module")}
    bad = {
        n: k for n, k in mods.items() if k not in ("CompiledPythonModule", "CompiledPythonPackage")
    }
    if set(mods) != set(expected) or bad:
        raise BuildFailureError(
            f"Nuitka module mismatch: {sorted(set(mods) ^ set(expected))} {bad}"
        )


PROBE_BOOT = "import json,sys;exec(open(sys.argv[1]).read());main(json.loads(sys.argv[2]))"


def validate_binary(job, src, work, comp, modules, py):
    """Run the validation probe offline against the compiled module."""
    emit("STEP", "Validating compiled module")
    check_dir = work / "check"
    check_dir.mkdir()
    # Inert placeholders: '.invalid' never resolves (RFC 6761) and the probe blocks all sockets.
    # The queue and other settings keep the application's own defaults.
    url = "redis://build.invalid/0"
    env = {
        "PATH": os.defpath,
        "HOME": str(check_dir),
        "APP_ENV": "test",
        "LOG_LEVEL": "CRITICAL",
        "SECRET_KEY": secrets.token_hex(16),
        "DATABASE_URL": "postgresql+psycopg://build@build.invalid/build",
        "REDIS_URL": url,
        "CELERY_BROKER_URL": url,
        "CELERY_RESULT_BACKEND": url,
        "STORAGE_ROOT": str(check_dir / "storage"),
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "LANGSMITH_TRACING": "false",
        "OTEL_SDK_DISABLED": "true",
        "OMP_NUM_THREADS": "2",
    }
    interp = (
        find_python(job["worker_python"], "worker_linux_python")
        if comp == "worker" and job.get("worker_python")
        else py
    )
    args = {
        "component": comp,
        "mode": "local",
        "code_dir": str(src / "pkg" / comp),
        "modules": modules,
        "tasks": job["tasks"],
        "worker_tasks": sorted(job["meta"]["compatibility"]["worker_tasks"]),
        "migration_head": job.get("migration_head"),
    }
    r = subprocess.run(
        [interp, "-W", "ignore", "-c", PROBE_BOOT, str(src / "probe.py"), json.dumps(args)],
        cwd=check_dir,
        env=env,
        capture_output=True,
        text=True,
        timeout=600,
    )
    line = next((ln for ln in r.stdout.splitlines() if ln.startswith("DFPROBE ")), None)
    if not line:
        raise BuildFailureError(
            f"Compiled module validation crashed:\n{(r.stdout + r.stderr)[-2500:]}"
        )
    results = json.loads(line[8:])
    for res in results:
        emit("CHECK", json.dumps(res))
    failed = [f"{x['name']}: {x['detail']}" for x in results if not x["ok"]]
    if failed:
        raise BuildFailureError("Compiled module validation failed: " + "; ".join(failed))
    shutil.rmtree(check_dir)


def build(job_tar, dest):
    """Compile, validate and package one component."""
    with tarfile.open(job_tar) as t:
        job = json.load(t.extractfile("job.json"))
    base = Path(configured(job, "work_dir", "linux_work_dir"))
    base.mkdir(parents=True, exist_ok=True)
    info = preflight(job)
    py = info["python_path"]
    # Dependency resolution needs the metadata installed in the build environment.
    if os.environ.get("DF_REEXEC") != "1" and os.path.abspath(sys.executable) != os.path.abspath(
        py
    ):
        argv = [py, os.path.abspath(__file__), *sys.argv[1:]]
        os.execve(py, argv, dict(os.environ, DF_REEXEC="1"))  # noqa: S606 - configured interpreter
    work = Path(tempfile.mkdtemp(prefix="dfb-", dir=base)).resolve()
    try:
        src = work / "in"
        with tarfile.open(job_tar) as t:
            t.extractall(src, filter="data")
        sys.path.insert(0, str(src))
        import package as pkgmod

        env = dict(
            os.environ,
            LC_ALL="C.UTF-8",
            TZ="UTC",
            PYTHONHASHSEED="0",
            PYTHONDONTWRITEBYTECODE="1",
            SOURCE_DATE_EPOCH=str(job["epoch"]),
        )
        env.pop("PYTHONPATH", None)
        comp, pkg, stage = job["component"], src / "pkg", src / "stage"
        modules = (stage / "modules.txt").read_text().split()
        meta = job["meta"]
        count = (
            wheels(job, src, work, pkg / "backend", py, env, pkgmod)
            if comp == "backend"
            else worker_lock(src)
        )

        jobs = job["jobs"] or min(os.cpu_count() or 4, 10)
        args = NUITKA_ARGS[:-1] + job["extra_args"] + NUITKA_ARGS[-1:]
        report = work / "nuitka.xml"
        emit("STEP", f"Compiling {len(modules)} modules with Nuitka {info['nuitka']} ({jobs} jobs)")
        run(
            [py, "-m", "nuitka", f"--jobs={jobs}", f"--report={report}", *args],
            "Nuitka compilation",
            cwd=stage,
            env=env,
        )
        check_report(report, modules)
        emit("STEP", f"{len(modules)} modules compiled natively")
        so = pkg / comp / pkgmod.SO_NAME
        shutil.copyfile(stage / "out" / pkgmod.SO_NAME, so)
        os.chmod(so, 0o644)

        validate_binary(job, src, work, comp, modules, py)
        meta[comp]["runtime_packages"] = count
        if comp == "worker":
            meta[comp]["artifact_sha256"] = pkgmod.sha256_file(so)
        meta["build"] = {k: v for k, v in info.items() if k != "python_path"}
        meta["build"]["nuitka_command"] = "python -m nuitka " + " ".join(args)
        (pkg / "RELEASE.json").write_text(json.dumps(meta, indent=2) + "\n")
        emit("STEP", "Writing manifest and validating package")
        pkgmod.write_manifest(pkg)
        n = pkgmod.validate_dir(pkg, comp)
        emit("STEP", f"Package valid ({n} files); creating archive")
        pkgmod.create_archive(pkg, job["top"], dest, job["epoch"], job["gzip_level"])
    finally:
        if not job.get("keep"):
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    try:
        if sys.argv[1] == "preflight":
            emit("RESULT", json.dumps(preflight(json.loads(sys.argv[2]))))
        else:
            build(sys.argv[2], sys.argv[3])
            emit("RESULT", "{}")
    except BuildFailureError as exc:
        emit("ERROR", json.dumps(str(exc)))
        sys.exit(1)
    except Exception:  # noqa: BLE001
        emit("ERROR", json.dumps(traceback.format_exc()))
        sys.exit(1)
