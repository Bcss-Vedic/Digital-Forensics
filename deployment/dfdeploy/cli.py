"""Command-line interface and the single-command workflow."""

from __future__ import annotations

import argparse
import os
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import config
from .build import KIT, Builder, LinuxRunner, Npm, executable, release_contract, require_inputs
from .config import ServerAConfig, ServerCConfig, ServerConfig
from .contract import verify_metadata
from .deployer import DEPLOY_STAGES, PENDING, Deployer
from .errors import BuildError, ConfigError, DeployError, PackageError, RecoveryError, UsageError
from .remote import Remote
from .reporting import Reporter, human_time
from .source import confirm_current, load_source
from .transport import make_transport
from .versioning import Release, Snapshot, make_release

STAGE_CONFIG = "Validating configuration"
STAGE_SOURCE = "Validating local source"
STAGE_LOCAL = "Validating local build environment"
STAGE_PACKAGE = "Packaging and validating release"
STAGE_ROLLBACK = "Rolling back to the previous release"
BUILD_STAGES = {
    "backend": "Building protected backend",
    "frontend": "Building frontend",
    "worker": "Building protected worker",
}
KIT_FILES = (
    "linux_build.py",
    "backend/stage.py",
    "backend/server-a-freeze.txt",
    "worker/stage_worker.py",
    "worker/requirements.lock",
)
MODES = {
    "dry-run": "read the current local code, check the configuration and print the plan without contacting a server",
    "preflight": "inspect the server without changing it",
    "build-only": "build artifacts without contacting the server",
    "rollback": "reselect the previous release, restoring it from backup if needed",
}
EXIT_INTERRUPTED = 130


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):
        raise UsageError(f"Invalid command line: {message}.")


def parser() -> argparse.ArgumentParser:
    """Create the argument parser."""
    p = _Parser(
        prog="deploy.py",
        description="Build the current local code and deploy it to one server in a single command. "
        "Services, ports and startup configuration are never modified.",
    )
    target = p.add_mutually_exclusive_group()
    target.add_argument(
        "--server-a", action="store_true", help="build and deploy backend and frontend"
    )
    target.add_argument("--server-c", action="store_true", help="build and deploy the worker")
    target.add_argument(
        "--init-config", action="store_true", help="create deploy_config.toml from the example"
    )
    mode = p.add_mutually_exclusive_group()
    for name, text in MODES.items():
        mode.add_argument(f"--{name}", dest="mode", action="store_const", const=name, help=text)
    p.set_defaults(mode="deploy")
    p.add_argument("--version", metavar="VERSION", help="version for this run, such as 0.1.0-rc2")
    p.add_argument(
        "--accept-contract", metavar="DIGEST", default="",
        help="accept one changed backend/worker contract that both servers will receive",
    )  # fmt: skip
    p.add_argument(
        "-c", "--config", help="configuration file (default: deployment/deploy_config.toml)"
    )
    p.add_argument("--no-color", action="store_true", help="plain output")
    p.add_argument("-v", "--verbose", action="store_true", help="also show detailed output")
    return p


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse and cross-check arguments."""
    args = parser().parse_args(argv)
    if args.init_config:
        if args.mode != "deploy" or args.version is not None or args.accept_contract:
            raise UsageError("--init-config cannot be combined with other actions.")
        return args
    if not (args.server_a or args.server_c):
        raise UsageError("No server selected.", "Pass --server-a or --server-c.")
    if args.accept_contract and args.mode not in ("deploy", "preflight"):
        raise UsageError("--accept-contract applies only to deployment and --preflight.")
    if args.version is not None and (not args.version.strip() or args.mode == "rollback"):
        raise UsageError("--version needs a value and does not apply to --rollback.")
    return args


def init_config(path: str | None) -> Path:
    """Create a private configuration file from the example."""
    dest = Path(path) if path else config.DEFAULT_CONFIG
    text = (config.DEPLOY_DIR / "deploy_config.example.toml").read_bytes()
    try:
        fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    except FileExistsError:
        raise ConfigError(f"{dest} already exists.", "Edit that file instead.") from None
    with os.fdopen(fd, "wb") as f:
        f.write(text)
    return dest


@dataclass
class Factories:
    """Construction hooks so that tests can substitute builds and servers."""

    transport: Callable = make_transport
    builder: Callable = Builder
    runner: Callable = LinuxRunner
    load_source: Callable = load_source
    confirm_current: Callable = confirm_current


class Workflow:
    """One invocation for one server."""

    def __init__(self, args: argparse.Namespace, rep: Reporter, factories: Factories):
        self.args, self.mode, self.rep, self.make = args, args.mode, rep, factories
        self.building = self.mode in ("deploy", "build-only", "dry-run")
        self.server: ServerConfig = (ServerAConfig if args.server_a else ServerCConfig)()
        self.peer = (ServerCConfig if args.server_a else ServerAConfig).name
        self.server_stage = f"Verifying {self.server.name} identity and destination"
        self.contract: dict = {}
        self.build_status = "not started"
        self.git = ""
        rep.server = self.server.name
        self.release: Release | None = None
        self.release_name = "not determined"
        self.snapshot: Snapshot | None = None
        self.artifacts: dict[str, dict] = {}
        self.deployer: Deployer | None = None
        self.checksum = "not performed"

    def _stages(self) -> list[str]:
        if self.mode == "rollback":
            return [STAGE_CONFIG, self.server_stage, STAGE_ROLLBACK]
        builds = self._stages_for_plan()
        local = [STAGE_SOURCE, *([STAGE_LOCAL] if self.building else [])]
        middle = {
            "deploy": [self.server_stage, *builds, *DEPLOY_STAGES],
            "build-only": builds,
            "preflight": [self.server_stage],
            "dry-run": [],
        }
        return [STAGE_CONFIG, *local, *middle[self.mode]]

    def run(self) -> str:
        """Execute the workflow and return the closing success message."""
        rep = self.rep
        rep.table([("Target server", self.server.name)], "Digital Forensics deployment")
        rep.plan(self._stages())

        rep.stage(STAGE_CONFIG)
        cfg = self.cfg = config.load_config(self.args.config)
        if not config.is_unset(cfg.local.log_dir) and self.mode != "dry-run":
            self._open_log(Path(cfg.local.log_dir))
        self.server = getattr(cfg, self.server.section)
        config.validate_run(cfg, self.server, building=self.building,
                            reading_repo=self.mode != "rollback", remote=self.mode != "build-only")  # fmt: skip
        rep.success(f"Configuration valid: {cfg.path}")
        if self.mode != "build-only":
            rep.info(f"Target: {self._target()}")
        for warning in cfg.warnings:
            if warning.startswith(self.server.section + "."):
                rep.warning(warning)
        if self.mode != "rollback":
            self._load_source()
        if self.building:
            self._check_local()
        if self.mode == "dry-run":
            return self._dry_run()
        if self.mode == "build-only":
            folder = self._build()
            return f"Artifacts for {self.server.name} were built in {folder}."
        return self._on_server()

    def _on_server(self) -> str:
        rep = self.rep
        rep.stage(self.server_stage)
        transport = self.make.transport(self.server, rep)
        try:
            self.deployer = d = Deployer(
                self.server, self.release_name if self.release else "",
                Remote(transport, self.server, rep), rep,
            )  # fmt: skip
            d.inspect()
            if self.mode == "rollback":
                rep.stage(STAGE_ROLLBACK)
                try:
                    d.rollback()
                finally:
                    self.release_name = d.release or self.release_name
                return f"{d.release} is selected again on {self.server.name}."
            d.check_compatibility(self.contract, self.args.accept_contract)
            if self.mode == "preflight":
                return f"Preflight checks for {self.server.name} passed. Nothing was changed."
            self._build()
            self.make.confirm_current(self.cfg, self.git, self.snapshot.sha256)
            d.deploy(self.artifacts)
            return f"Artifacts for {self.release_name} deployed to {self.server.name}."
        finally:
            transport.close()

    def _open_log(self, folder: Path) -> None:
        try:
            self.rep.info(f"Log file: {self.rep.open_log(folder)}")
        except OSError as exc:
            raise ConfigError(
                f"Cannot create a log in {folder}.", "Verify local.log_dir.", str(exc)
            ) from None

    def _target(self) -> str:
        s = self.server
        if self.mode == "build-only" or config.is_unset(s.host):
            return s.name
        return f"{s.name} ({s.username}@{s.host}:{s.port}) {s.production_root}"

    def _load_source(self) -> None:
        self.rep.stage(STAGE_SOURCE)
        self.git = executable(self.cfg.local, "git_executable")
        source = self.make.load_source(self.cfg, self.git, self.rep)
        self.snapshot = source.snapshot
        for name in KIT_FILES:
            if not (KIT / name).is_file():
                raise BuildError(
                    f"Build kit file missing: {KIT / name}.", "Restore deployment/buildkit."
                )
        require_inputs(self.snapshot, self.server.components, source.branch)
        self.contract = release_contract(self.snapshot)
        release = self.release = make_release(
            self.snapshot, self.cfg.release, self.args.version,
            commit=source.commit, branch=source.branch, epoch=source.epoch,
            local_digest=source.snapshot.sha256 if source.local else "",
        )  # fmt: skip
        worker = "worker" in self.server.components
        self.release_name = (
            release.worker_id(self.cfg.release.worker_prefix) if worker else release.release_id
        )
        self.rep.success(f"Release ID: {self.release_name}", release=self.release_name)
        self.rep.info(f"Shared backend/worker release: {release.release_id}, "
                      f"contract {self.contract['digest']}")  # fmt: skip

    def _check_local(self) -> None:
        self.rep.stage(STAGE_LOCAL)
        local = self.cfg.local
        executable(local, "python_executable")
        if "frontend" in self.server.components and not self.cfg.build.frontend_in_linux:
            Npm(local)
        self.runner = self.make.runner(self.cfg.build, self.rep)
        if self.mode == "dry-run":
            self.rep.info(f"Build environment: {self.runner.describe()}")
            return
        info = self.runner.preflight()
        self.rep.success(
            f"Build environment: {self.runner.describe()} ({info['os']}, Nuitka {info['nuitka']})"
        )

    def _build(self) -> Path:
        builder = self.make.builder(
            self.cfg, self.rep, self.release, self.snapshot, self.contract, runner=self.runner
        )
        self.build_status = "FAILED"
        with builder as b:
            for comp in self.server.components:
                self.rep.stage(BUILD_STAGES[comp])
                self.build_status = f"FAILED while building the {comp}"
                self.artifacts[comp] = b.build(comp)
            self.rep.stage(STAGE_PACKAGE)
            self.build_status = "FAILED while validating the release"
            verify_metadata(self.artifacts, self.release, self.contract, self.release_name)
        self.build_status = f"SUCCEEDED ({', '.join(self.artifacts)}) in {b.out}"
        self.checksum = "PASSED (local archives validated)"
        self.rep.success("Release metadata matches the selected commit and contract")
        return b.out

    def _dry_run(self) -> str:
        self.rep.table([], "Plan")
        lines = [f"{self.server_stage} ({self.server.host} {self.server.production_root})",
                 *self._stages_for_plan(), *DEPLOY_STAGES,
                 f"Place the release in {self.server.releases_dir}/{self.release_name}",
                 "Leave all services and their configuration unchanged"]  # fmt: skip
        for line in lines:
            self.rep.info(line)
        return "Dry run complete. No server was contacted and nothing was built."

    def _stages_for_plan(self) -> list[str]:
        return [BUILD_STAGES[c] for c in self.server.components] + [STAGE_PACKAGE]

    def _recovery(self) -> str:
        if self.deployer and self.deployer.status.startswith("UNKNOWN"):
            flag = "--" + self.server.section.replace("_", "-")
            return f"Follow the action above, then check with: {flag} --preflight"
        return "No recovery needed. Existing releases and running services were not changed."

    def summary(self, ok: bool, elapsed: float) -> None:
        """Print the closing status table."""
        d = self.deployer
        rows = [("Target server", self._target()),
                ("Git commit", self.rep.commit or "not determined"),
                ("Release ID", self.release_name)]  # fmt: skip
        if self.release:
            rows.append(("Contract", self.contract["digest"]))
        if self.building:
            rows.append(("Build status", self.build_status))
        if d:
            checked = d.checksum if d.checksum != "not performed" else self.checksum
            rows += [("Target state", d.detection), ("Backup", d.backup), ("Checksum", checked),
                     ("Model dependencies", d.model_status),
                     ("Artifact deployment", d.status), ("Runtime activation", d.runtime)]  # fmt: skip
        else:
            rows += [("Checksum", self.checksum), ("Artifact deployment", "NOT DEPLOYED - no server contacted"),
                     ("Runtime activation", "UNCHANGED")]  # fmt: skip
        if not ok:
            state = d.status.split(" - ")[0] if d else "NOT DEPLOYED"
            rows += [("Failed stage", self.rep.stage_name),
                     (f"{self.server.name} state", state),
                     (f"{self.peer} state", "UNCHANGED - not contacted by this command"),
                     ("Recovery", self._recovery())]  # fmt: skip
        if self.rep.warnings:
            rows.append(("Warnings", str(len(self.rep.warnings))))
        rows += [("Duration", human_time(elapsed)), ("Log", self.rep.log_location)]
        level = "FAILED" if not ok else "WARNING" if self.rep.warnings else "SUCCESS"
        self.rep.table(rows, f"RESULT: {level}", level)


def main(argv: list[str] | None = None, *, factories: Factories | None = None,
         reporter: Reporter | None = None) -> int:  # fmt: skip
    """Run the utility and return its exit code."""
    rep = reporter or Reporter()
    start, flow = time.monotonic(), None
    try:
        args = parse_args(argv)
        if reporter is None:
            rep = Reporter(color=False if args.no_color else None, verbose=args.verbose)
        if args.init_config:
            rep.banner("SUCCESS", f"Created {init_config(args.config)}. Fill in its placeholders.")
            return 0
        flow = Workflow(args, rep, factories or Factories())
        message = flow.run()
    except (KeyboardInterrupt, Exception) as exc:  # noqa: BLE001 - last resort; always reported
        error, code = _as_error(exc, rep)
        rep.error(error, code)
        if flow:
            if isinstance(error, PackageError):
                flow.checksum = "FAILED (local artifact)"
            flow.summary(False, time.monotonic() - start)
        return code
    else:
        rep.write()
        rep.banner("SUCCESS", message)
        if flow.mode in ("deploy", "rollback"):
            rep.warnings.append(PENDING)
            rep.banner("WARNING", PENDING)
        flow.summary(True, time.monotonic() - start)
        return 0
    finally:
        rep.close()


def _as_error(exc: BaseException, rep: Reporter) -> tuple[DeployError, int]:
    if isinstance(exc, DeployError):
        cause = exc.__context__
        if isinstance(exc, RecoveryError) and cause is not None:
            exc.detail = f"Original failure: {cause}\n{exc.detail}"
        return exc, exc.exit_code
    if isinstance(exc, KeyboardInterrupt):
        return (
            DeployError("Interrupted by the user.", "Run the command again when ready."),
            EXIT_INTERRUPTED,
        )
    trace = traceback.format_exc()
    rep.record("ERROR", trace)
    error = DeployError(
        f"Unexpected error: {type(exc).__name__}: {exc}",
        "See the traceback in the log and report it to the maintainer of this tool.",
        "" if rep.log_path else trace,
    )
    return error, error.exit_code
