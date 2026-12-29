"""Local build source: the code currently present in the developer's checkout.

The working tree is read, never modified. Tracked files, local edits and untracked build
inputs are included. Ignored files, secrets and model weights are refused later by the snapshot.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from .config import DEPLOY_DIR, DeployConfig
from .errors import SourceError
from .reporting import Reporter
from .versioning import COMMIT_RE, Snapshot, collect_sources, is_build_input

TOOL_DIR = "deployment"
# Parts of this utility that take part in building a release.
TOOL_PATHS = ("deploy.py", "dfdeploy/", "buildkit/")
GIT_TIMEOUT = 300
INHERITED_ENV = ("GIT_SSH", "GIT_SSH_COMMAND", "GIT_ASKPASS", "GIT_CONFIG_GLOBAL")
BUILD_ROOTS = ("backend", "frontend", "deploy")


@dataclass
class Source:
    """The local checkout selected for this run and its build inputs."""

    commit: str
    branch: str
    epoch: int
    snapshot: Snapshot
    local: bool = False


def git_env(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return an environment in which Git cannot prompt or be redirected to another repository."""
    environ = os.environ if environ is None else environ
    env = {k: v for k, v in environ.items() if not k.upper().startswith("GIT_")}
    env.update({k: environ[k] for k in INHERITED_ENV if k in environ})
    env.update(GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1", LC_ALL="C")
    return env


class Git:
    """Runs non-interactive Git commands against one repository, with hooks disabled."""

    def __init__(self, exe: str, repo: Path | str):
        self.exe, self.repo = exe, str(repo)

    def __call__(self, *args: str) -> str:
        """Run a command and return its output, or raise ``SourceError``."""
        options = ["--no-optional-locks", "-c", "core.autocrlf=false", "-c", "core.longpaths=true",
                   "-c", f"core.hooksPath={os.devnull}", "-C", self.repo]  # fmt: skip
        try:
            r = subprocess.run([self.exe, *options, *args], capture_output=True,
                               stdin=subprocess.DEVNULL, env=git_env(), timeout=GIT_TIMEOUT,
                               check=False)  # fmt: skip
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise SourceError(f"'git {args[0]}' did not complete.", detail=str(exc)) from None
        if r.returncode:
            raise SourceError(
                f"'git {args[0]}' failed in {self.repo}.",
                detail=r.stderr.decode("utf-8", "replace").strip(),
            )
        return r.stdout.decode("utf-8", "replace").rstrip("\n")


def tool_files(root: Path, names: list[str] | None = None) -> dict[str, bytes]:
    """Return the executable content of one copy of this utility."""
    if names is None:
        found = [
            root / "deploy.py",
            *(root / "dfdeploy").rglob("*"),
            *(root / "buildkit").rglob("*"),
        ]
        names = [p.relative_to(root).as_posix() for p in found if p.is_file()]
    return {
        n: (root / n).read_bytes().replace(b"\r\n", b"\n")
        for n in names
        if n.startswith(TOOL_PATHS)
        and "__pycache__" not in n
        and not n.endswith((".pyc", ".DS_Store"))
    }


def check_tool(repo: Path, tool: Path = DEPLOY_DIR) -> None:
    """Refuse to run when the local checkout does not contain this same utility."""
    present = repo / TOOL_DIR / "deploy.py"
    if not present.is_file():
        raise SourceError(
            f"{repo} does not contain the deployment utility ({TOOL_DIR}/deploy.py).",
            "Run the command from a checkout that contains deployment/. Nothing was deployed.",
        )
    committed = tool_files(repo / TOOL_DIR)
    running = tool_files(tool)
    changed = [
        n for n in sorted(committed.keys() | running.keys()) if committed.get(n) != running.get(n)
    ]
    if changed:
        raise SourceError(
            f"The deployment utility in {tool} differs from the one in {repo / TOOL_DIR}.",
            "Run the deployment command from the same checkout that contains this utility. "
            "Nothing was deployed.",
            "\n".join(TOOL_DIR + "/" + n for n in changed[:30]),
        )


def _listed(git: Git, *args: str) -> list[str]:
    return [name for name in git("ls-files", "-z", *args).split("\0") if name]


def local_files(git: Git, repo: Path) -> list[str]:
    """Return current build-input paths, including local edits and untracked files."""
    names = []
    for rel in sorted(set(_listed(git) + _listed(git, "--others", "--exclude-standard"))):
        if not is_build_input(rel):
            continue
        path = repo / rel
        if path.is_symlink():
            raise SourceError(
                f"Symlinks are not allowed in build inputs: {rel}.",
                "Replace the link with a regular file.",
            )
        if path.is_file():
            names.append(rel)
    return names


def local_changes(git: Git) -> bool:
    """Return whether any build input differs from the current commit."""
    return bool(git("status", "--porcelain", "--untracked-files=all", "--", *BUILD_ROOTS))


def read_local_snapshot(cfg: DeployConfig, exe: str) -> Snapshot:
    """Read the current local build inputs."""
    repo = Path(cfg.local.repo_path).resolve()
    git = Git(exe, repo)
    return collect_sources(repo, local_files(git, repo))


def confirm_current(cfg: DeployConfig, exe: str, snapshot_sha256: str) -> None:
    """Stop when the local build inputs changed during the build."""
    latest = read_local_snapshot(cfg, exe)
    if latest.sha256 != snapshot_sha256:
        raise SourceError(
            "The local source changed during the build.",
            "Run the command again to build the current local code. Nothing was deployed.",
        )


def load_source(cfg: DeployConfig, exe: str, rep: Reporter, tool: Path = DEPLOY_DIR) -> Source:
    """Read the build inputs from the current local checkout."""
    repo = Path(cfg.local.repo_path).resolve()
    git = Git(exe, repo)
    if Path(git("rev-parse", "--show-toplevel")).resolve() != repo:
        raise SourceError(f"{repo} is not the root of a Git repository.", "Verify local.repo_path.")
    commit = git("rev-parse", "--verify", "HEAD^{commit}")
    if not COMMIT_RE.fullmatch(commit):
        raise SourceError(f"The local checkout has no usable commit: {commit}.")
    branch = git("rev-parse", "--abbrev-ref", "HEAD")
    check_tool(repo, tool)
    snapshot = collect_sources(repo, local_files(git, repo))
    if not snapshot.files:
        raise SourceError(f"No build inputs were found in {repo}.", "Verify local.repo_path.")
    changed = local_changes(git)
    rep.commit = commit
    label = f"{branch}, with local changes" if changed else branch
    rep.success(f"Git commit: {commit} ({label})", commit=commit, branch=branch)
    rep.success(f"Read {len(snapshot.files)} files from the current local checkout")
    if changed:
        rep.warning("Local edits and untracked build files are included in this release")
    else:
        rep.info("The local build inputs match the current commit")
    return Source(
        commit, branch, int(git("show", "-s", "--format=%ct", commit)), snapshot, changed
    )
