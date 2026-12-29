"""Client and server path handling."""

from __future__ import annotations

import ntpath
import os
import posixpath
import re
from collections.abc import Mapping
from pathlib import Path

from .errors import ConfigError

SAFE_REMOTE = re.compile(r"^/[A-Za-z0-9._/@+-]+$")
WIN_ABSOLUTE = re.compile(r"^([A-Za-z]:[\\/]|\\\\)")


def resolve_path(
    value: str,
    base: str,
    *,
    windows: bool | None = None,
    home: str | None = None,
    env: Mapping[str, str] | None = None,
) -> str:
    """Expand ``~`` and environment variables and anchor a relative client path at ``base``.

    The flavour can be forced so that Windows and POSIX rules are testable on any host.
    """
    windows = (os.name == "nt") if windows is None else windows
    mod = ntpath if windows else posixpath
    env = os.environ if env is None else env
    home = home or str(Path.home())

    def variable(match: re.Match) -> str:
        name = match.group(1) or match.group(2) or match.group(3)
        if name not in env:
            raise ConfigError(f"Path '{value}' uses the undefined environment variable '{name}'.")
        return env[name]

    pattern = r"\$\{(\w+)\}|\$(\w+)|%(\w+)%" if windows else r"\$\{(\w+)\}|\$(\w+)|(%^)"
    path = re.sub(pattern, variable, value.strip())
    if not windows and (WIN_ABSOLUTE.match(path) or "\\" in path):
        raise ConfigError(f"'{value}' looks like a Windows path and is not valid on this system.")
    seps = ("/", "\\") if windows else ("/",)
    if path == "~":
        path = mod.join(home, "")
    elif path[:1] == "~" and path[1:2] in seps:
        path = mod.join(home, path[2:].lstrip("/\\" if windows else "/"))
    elif path.startswith("~"):
        raise ConfigError(f"Unsupported home expansion in '{value}'. Use '~/'.")
    if windows and path[:1] in seps and not path.startswith(("\\\\", "//")):
        raise ConfigError(f"'{value}' is not a full Windows path. Include a drive letter.")
    if not mod.isabs(path):
        path = mod.join(base, path)
    return mod.normpath(path)


def to_wsl_path(path: str, mount_root: str) -> str:
    """Translate a Windows drive path to its location under the WSL mount root."""
    match = re.match(r"^([A-Za-z]):[\\/]?(.*)$", path)
    if not match:
        raise ConfigError(f"Cannot map '{path}' into WSL. Use a path on a local drive letter.")
    rest = match.group(2).replace("\\", "/").strip("/")
    return f"{mount_root.rstrip('/')}/{match.group(1).lower()}/{rest}".rstrip("/")


def remote_path(key: str, value: str, root: str = "", depth: int = 2) -> str:
    """Validate a path on a Linux system. With ``root``, a relative value is placed under it."""
    if root and not value.startswith("/"):
        value = posixpath.join(root, value)
    if not SAFE_REMOTE.match(value) or ".." in value.split("/"):
        raise ConfigError(
            f"{key} must be a plain POSIX path using letters, digits and '._/@+-': {value!r}."
        )
    norm = posixpath.normpath(value)
    if norm.count("/") < depth:
        raise ConfigError(f"{key} is too close to the filesystem root: {value!r}.")
    return norm


def inside(child: str, parent: str) -> bool:
    """Return whether ``child`` equals or lies below ``parent``."""
    return child == parent or child.startswith(parent.rstrip("/") + "/")


def overlaps(first: str, second: str) -> bool:
    """Return whether either path contains the other."""
    return inside(first, second) or inside(second, first)
