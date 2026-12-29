"""Isolated build source: the latest commit of origin/main.

The developer's working tree is never read as source and never modified. The only changes to the
local repository are fetched objects, the remote-tracking ref and a temporary worktree entry.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from .config import DEPLOY_DIR, DeployConfig
from .errors import SourceError
from .reporting import Reporter
from .versioning import COMMIT_RE, Snapshot, collect_sources, is_build_input

# Fixed by policy: releases come only from this branch.
REMOTE, BRANCH = "origin", "main"
UPSTREAM = f"{REMOTE}/{BRANCH}"
TOOL_DIR = "deployment"
# Parts of this utility that take part in building a release.
TOOL_PATHS = ("deploy.py", "dfdeploy/", "buildkit/")
GIT_TIMEOUT = 300
INHERITED_ENV = ("GIT_SSH", "GIT_SSH_COMMAND", "GIT_ASKPASS", "GIT_CONFIG_GLOBAL")


@dataclass
class Source:
    """The commit selected for this run and its build inputs."""

    commit: str
    branch: str
    epoch: int
    snapshot: Snapshot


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


def fetch_commit(git: Git) -> str:
    """Fetch origin/main and return the commit that the remote advertises for it."""
    if REMOTE not in git("remote").split():
        raise SourceError(
            f"The repository {git.repo} has no remote named '{REMOTE}'.",
            f"Add the shared repository as '{REMOTE}', or verify local.repo_path.",
        )
    ref, tracking = f"refs/heads/{BRANCH}", f"refs/remotes/{UPSTREAM}"
    # Only the remote-tracking ref moves. The '+' keeps it equal to the remote after a rewrite.
    git("fetch", "--no-tags", "--no-recurse-submodules", "--", REMOTE, f"+{ref}:{tracking}")
    commit = git("rev-parse", "--verify", f"{tracking}^{{commit}}")
    advertised = [line.split() for line in git("ls-remote", "--", REMOTE, ref).splitlines()]
    if not COMMIT_RE.fullmatch(commit) or [sha for sha, name in advertised if name == ref] != [
        commit
    ]:
        raise SourceError(
            f"The fetched commit {commit} does not match {UPSTREAM}.",
            "The branch may have just moved. Run the command again.",
        )
    return commit


def confirm_current(cfg: DeployConfig, exe: str, commit: str) -> None:
    """Stop when origin/main moved during the build, so that no stale commit is deployed."""
    latest = fetch_commit(Git(exe, Path(cfg.local.repo_path).resolve()))
    if latest != commit:
        raise SourceError(
            f"{UPSTREAM} moved from {commit[:12]} to {latest[:12]} during the build.",
            "Run the command again to build the latest commit. Nothing was deployed.",
        )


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


def check_tool(worktree: Path, tracked: list[str], where: str, local: Path = DEPLOY_DIR) -> None:
    """Refuse to run when this utility differs from the one committed at ``where``."""
    prefix = TOOL_DIR + "/"
    committed = tool_files(
        worktree / TOOL_DIR, [t[len(prefix) :] for t in tracked if t.startswith(prefix)]
    )
    if "deploy.py" not in committed:
        raise SourceError(
            f"{where} does not contain the deployment utility ({TOOL_DIR}/deploy.py).",
            f"Merge the reviewed deployment utility into {BRANCH}. A local copy is never used "
            "to build a release. Nothing was deployed.",
        )
    running = tool_files(local)
    changed = [
        n for n in sorted(committed.keys() | running.keys()) if committed.get(n) != running.get(n)
    ]
    if changed:
        raise SourceError(
            f"The deployment utility in {local} differs from the one committed in {where}.",
            f"Update your checkout to {UPSTREAM}, or merge your changes first. Your local edits "
            "were left in place and nothing was deployed.",
            "\n".join(prefix + n for n in changed[:30]),
        )


def tracked_files(git: Git, commit: str) -> list[str]:
    """List the files recorded in a commit."""
    files = []
    for entry in filter(None, git("ls-tree", "-r", "-z", "--full-tree", commit).split("\0")):
        info, path = entry.split("\t", 1)
        mode = info.split()[0]
        if mode == "120000" and is_build_input(path):  # Windows checkouts may hide links
            raise SourceError(f"Symlinks are not allowed in build inputs: {path}.",
                              "Replace the link with a regular file.")  # fmt: skip
        if mode != "160000":  # submodules carry no content
            files.append(path)
    return files


def verify_worktree(git: Git, commit: str) -> None:
    """Confirm that the temporary worktree is detached, clean and at ``commit`` == origin/main."""
    head, upstream = git("rev-parse", "HEAD"), git("rev-parse", f"refs/remotes/{UPSTREAM}")
    if head != commit or upstream != commit:
        raise SourceError(
            f"The isolated worktree is at {head} and {UPSTREAM} is at {upstream}; expected {commit}.",
            "Run the command again.",
        )
    if git("rev-parse", "--abbrev-ref", "HEAD") != "HEAD":
        raise SourceError("The isolated worktree is not detached.")
    if git("status", "--porcelain", "--untracked-files=all"):
        raise SourceError("The isolated worktree contains unexpected changes.")


def _read_worktree(git: Git, tmp: Path, commit: str, tracked: list[str], where: str,
                   rep: Reporter, tool: Path) -> Snapshot:  # fmt: skip
    try:
        tmp.mkdir(parents=True, exist_ok=True)
        holder = Path(tempfile.mkdtemp(prefix="source-", dir=tmp)).resolve()
    except OSError as exc:
        raise SourceError(
            f"Cannot create a worktree in {tmp}.", "Verify local.temp_dir.", str(exc)
        ) from None
    tree = holder / "src"
    try:
        git("worktree", "add", "--detach", "--quiet", str(tree), f"refs/remotes/{UPSTREAM}")
        try:
            verify_worktree(Git(git.exe, tree), commit)
            check_tool(tree, tracked, where, tool)
            return collect_sources(tree, tracked)
        finally:
            try:
                git("worktree", "remove", str(tree))
            except SourceError as exc:
                rep.warning(f"Could not remove the temporary worktree {tree}: {exc.detail}")
    finally:
        if not any(holder.iterdir()):
            holder.rmdir()


def load_source(cfg: DeployConfig, exe: str, rep: Reporter, tool: Path = DEPLOY_DIR) -> Source:
    """Read the build inputs from a temporary detached worktree of the latest origin/main."""
    repo = Path(cfg.local.repo_path).resolve()
    git = Git(exe, repo)
    if Path(git("rev-parse", "--show-toplevel")).resolve() != repo:
        raise SourceError(f"{repo} is not the root of a Git repository.", "Verify local.repo_path.")
    rep.info(f"Fetching {UPSTREAM} in {repo}")
    commit = fetch_commit(git)
    rep.commit = commit
    rep.success(f"Git commit: {commit} ({UPSTREAM})", commit=commit, branch=UPSTREAM)
    tracked = tracked_files(git, commit)
    where = f"{UPSTREAM} ({commit[:12]})"
    if f"{TOOL_DIR}/deploy.py" not in tracked:
        check_tool(repo, [], where, tool)  # always raises; avoids a needless checkout
    snapshot = _read_worktree(git, Path(cfg.local.temp_dir), commit, tracked, where, rep, tool)
    if not snapshot.files:
        raise SourceError(f"No build inputs were found in {where}.", "Verify local.repo_path.")
    rep.success(f"Read {len(snapshot.files)} committed files from an isolated worktree")
    rep.info("Local changes, local commits and untracked files are excluded")
    return Source(commit, UPSTREAM, int(git("show", "-s", "--format=%ct", commit)), snapshot)
