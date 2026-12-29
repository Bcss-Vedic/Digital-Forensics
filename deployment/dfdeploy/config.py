"""TOML configuration loading and validation.

Environment-specific values (paths, hosts, accounts, ports, unit names, executables) have no
defaults here. Empty values below only mean "unset".
"""

from __future__ import annotations

import getpass
import os
import re
import stat
import sys
import tomllib
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import ClassVar

from .errors import ConfigError
from .paths import inside, overlaps, remote_path, resolve_path

DEPLOY_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = DEPLOY_DIR / "deploy_config.toml"
AUTO = "auto"  # explicit opt-in to PATH discovery for a local executable

HOST_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._:-]*$")
USER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9._-]*$")
NAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.@-]*$")
VAR_RE = re.compile(r"^[A-Za-z_]\w*$")
PLACEHOLDER_RE = re.compile(r"<[^<>]+>")
MANAGED_DIRS = ("releases_dir", "incoming_dir", "backups_dir")

# Settings of earlier versions that controlled services, migrations or cross-server checks.
RETIRED_SECTIONS = {"compat", "retention"}
RETIRED_KEYS = {
    "sudo_password", "sudo_password_env", "systemd_unit_dir", "health_host", "backend_port",
    "frontend_port", "health_live_path", "health_path", "accepted_health", "health_timeout",
    "smoke_test", "smoke_backend_port", "migrations", "migration_backup", "unit_copy", "worker_service",
    "service_user", "service_group", "backend_live_path", "service_state", "connectivity",
    "stable_seconds", "backend_service", "frontend_service", "verify_embedding_model",
}  # fmt: skip
RETIRED_RELEASE_KEYS = {"mark_dirty", "allow_dirty"}  # builds now use committed code only


def is_unset(value) -> bool:
    """Return whether a value is empty or still holds an example placeholder."""
    if isinstance(value, str):
        return not value.strip() or bool(PLACEHOLDER_RE.search(value))
    if isinstance(value, (list, dict)):
        items = list(value.values()) if isinstance(value, dict) else value
        return not items or any(is_unset(item) for item in items)
    return not value


def missing_error(missing: list[str], where: Path | str | None = None) -> ConfigError:
    """Build one error naming every missing key."""
    keys = "\n".join(f"  - {key}" for key in missing)
    return ConfigError(
        f"Required configuration is missing or still a placeholder:\n{keys}",
        f"Set these keys in {where or DEFAULT_CONFIG}. "
        "deploy_config.example.toml explains each key.",
    )


class Secret:
    """A credential that never appears through repr() or str()."""

    __slots__ = ("_value",)

    def __init__(self, value: str = ""):
        self._value = value

    def get(self) -> str:
        """Return the clear value. Call only where the secret is used."""
        return self._value

    def __bool__(self):
        return bool(self._value)

    def __repr__(self):
        return "Secret(***)" if self._value else "Secret()"

    __str__ = __repr__


@dataclass
class LocalConfig:
    """[local]: paths and executables on the developer's computer."""

    repo_path: str = ""
    python_executable: str = ""
    node_executable: str = ""
    npm_executable: str = ""
    git_executable: str = ""
    output_dir: str = ""
    temp_dir: str = ""
    log_dir: str = ""
    keep_temp: bool = False
    min_free_mb: int = 8192


@dataclass
class ReleaseConfig:
    """[release]: how release identifiers are formed."""

    version: str = "auto"
    release_type: str = ""
    prefix: str = ""
    worker_prefix: str = ""
    hash_length: int = 12


@dataclass
class BuildConfig:
    """[build]: the Linux build environment."""

    runner: str = ""  # native | wsl | docker
    wsl_distro: str = ""
    wsl_user: str = ""
    wsl_mount_root: str = ""
    docker_image: str = ""
    docker_volume: str = ""
    docker_cache_dir: str = ""
    docker_mount_root: str = ""
    linux_python: str = ""
    worker_linux_python: str = ""
    linux_work_dir: str = ""
    wheelhouse: str = ""
    extra_wheelhouses: list = field(default_factory=list)
    nuitka_version: str = "4.4.4"
    nuitka_jobs: int = 0
    nuitka_extra_args: list = field(default_factory=list)
    max_glibc: str = "2.39"
    gzip_level: int = 1
    frontend_in_linux: bool = False
    linux_node_dir: str = ""
    frontend_env: dict = field(default_factory=dict)
    timeout_seconds: int = 7200


@dataclass
class SafetyConfig:
    """[safety]: hosts that must never be contacted."""

    forbidden_hosts: list = field(default_factory=list)


@dataclass
class ServerConfig:
    """One target server. ``name`` and ``section`` are fixed by the subclasses."""

    name: ClassVar[str] = ""
    section: ClassVar[str] = ""
    components: ClassVar[tuple[str, ...]] = ()

    host: str = ""
    username: str = ""
    port: int = 0
    auth: str = ""  # key | password | agent
    transport: str = "auto"  # auto | openssh | paramiko
    ssh_key_path: str = ""
    key_passphrase_env: str = ""
    password: Secret = field(default_factory=Secret)
    password_env: str = ""
    password_file: str = ""
    known_hosts: str = ""
    strict_host_key_checking: str = "yes"
    expected_hostname: str = ""
    connect_timeout: int = 15
    command_timeout: int = 1800
    transfer_retries: int = 2
    production_root: str = ""
    releases_dir: str = ""
    incoming_dir: str = ""
    backups_dir: str = ""
    shared_dir: str = ""
    storage_dir: str = ""
    env_file: str = ""
    remote_python: str = ""
    min_free_mb: int = 2048
    required_dependencies: list = field(default_factory=list)
    required_env: list = field(default_factory=list)
    release_group: str = ""
    validate_runtime: bool = True
    check_model_dependencies: bool = True
    keep_archives: bool = False
    services: dict = field(default_factory=dict)
    model_dirs: dict = field(default_factory=dict)
    model_env: dict = field(default_factory=dict)
    venv_dir: str = ""

    def key(self, name: str) -> str:
        """Return the fully qualified configuration key, such as ``server_a.host``."""
        return f"{self.section}.{name}"


@dataclass
class ServerAConfig(ServerConfig):
    """[server_a]: backend and frontend host."""

    name: ClassVar[str] = "Server A"
    section: ClassVar[str] = "server_a"
    components: ClassVar[tuple[str, ...]] = ("backend", "frontend")


@dataclass
class ServerCConfig(ServerConfig):
    """[server_c]: worker host."""

    name: ClassVar[str] = "Server C"
    section: ClassVar[str] = "server_c"
    components: ClassVar[tuple[str, ...]] = ("worker",)


@dataclass
class DeployConfig:
    """The whole configuration file."""

    path: Path
    local: LocalConfig = field(default_factory=LocalConfig)
    release: ReleaseConfig = field(default_factory=ReleaseConfig)
    build: BuildConfig = field(default_factory=BuildConfig)
    safety: SafetyConfig = field(default_factory=SafetyConfig)
    server_a: ServerAConfig = field(default_factory=ServerAConfig)
    server_c: ServerCConfig = field(default_factory=ServerCConfig)
    warnings: list = field(default_factory=list)


SECTIONS = {
    "local": LocalConfig,
    "release": ReleaseConfig,
    "build": BuildConfig,
    "safety": SafetyConfig,
    "server_a": ServerAConfig,
    "server_c": ServerCConfig,
}
SERVER_REQUIRED = (
    "host", "expected_hostname", "username", "port", "auth", "known_hosts", "production_root", *MANAGED_DIRS,
    "shared_dir", "storage_dir", "env_file", "remote_python",
)  # fmt: skip


def _retired(keys: Iterable[str]) -> ConfigError:
    return ConfigError(
        "These settings are no longer supported: " + ", ".join(sorted(keys)) + ".",
        "Remove them. This tool deploys artifacts only: it never manages services, migrations "
        "or models. See deploy_config.example.toml for the current keys.",
    )


def _section(name: str, cls, data: dict):
    if not isinstance(data, dict):
        raise ConfigError(f"[{name}] must be a table.")
    obj = cls()
    known = {f.name: getattr(obj, f.name) for f in fields(cls)}
    if cls is ReleaseConfig and (old := set(data) & RETIRED_RELEASE_KEYS):
        raise ConfigError(
            "These settings are no longer supported: "
            + ", ".join(f"{name}.{key}" for key in sorted(old))
            + ".",
            "Remove them. Releases are built only from the latest origin/main commit.",
        )
    if issubclass(cls, ServerConfig) and (old := set(data) & RETIRED_KEYS):
        raise _retired(f"{name}.{key}" for key in old)
    for key, value in data.items():
        if key not in known:
            raise ConfigError(f"Unknown setting '{name}.{key}'.")
        default = known[key]
        if isinstance(default, Secret):
            if not isinstance(value, str):
                raise ConfigError(f"{name}.{key} must be a string.")
            value = Secret("" if PLACEHOLDER_RE.fullmatch(value) else value)
        elif isinstance(value, str) and type(default) is int and PLACEHOLDER_RE.fullmatch(value):
            continue  # reported later if this section is used
        elif type(value) is not type(default):
            raise ConfigError(f"{name}.{key} must be of type {type(default).__name__}.")
        if isinstance(value, list) and not all(isinstance(v, str) for v in value):
            raise ConfigError(f"{name}.{key} must be a list of strings.")
        if isinstance(value, dict) and not all(isinstance(v, str) for v in value.values()):
            raise ConfigError(f"[{name}.{key}] values must be strings.")
        setattr(obj, key, value)
    return obj


def _choice(key: str, value: str, choices: tuple[str, ...]) -> None:
    if value not in choices:
        raise ConfigError(f"{key} must be one of: {', '.join(choices)}.")


def check_private_file(path: Path, what: str) -> None:
    """Refuse secret files readable by others on POSIX."""
    if os.name != "nt" and path.exists() and stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ConfigError(f"{what} {path} is readable by other users.", f"Run: chmod 600 '{path}'")


def _executable(value: str, base: str) -> str:
    if is_unset(value) or value == AUTO:
        return value
    if "/" in value or "\\" in value or value.startswith(("~", "$", "%")):
        return resolve_path(value, base)
    return value


def _local(value: str, base: str) -> str:
    return value if is_unset(value) else resolve_path(value, base)


def _read_toml(path: Path) -> dict:
    if not path.is_file():
        raise ConfigError(
            f"Configuration file not found: {path}.",
            "Run 'python deployment/deploy.py --init-config' and fill in the placeholders.",
        )
    try:
        return tomllib.loads(path.read_bytes().decode("utf-8-sig"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(
            f"Invalid TOML in {path}: {exc}.", "Fix the syntax. Put Windows paths in single quotes."
        ) from None
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"Cannot read {path}: {exc}.") from None


def load_config(path: Path | str | None = None) -> DeployConfig:
    """Read a configuration file and check everything that applies to every command."""
    path = Path(path or DEFAULT_CONFIG).expanduser().resolve()
    data = _read_toml(path)
    if old := set(data) & RETIRED_SECTIONS:
        raise _retired(f"[{name}]" for name in old)
    if unknown := set(data) - set(SECTIONS):
        raise ConfigError(f"Unknown configuration section(s): {', '.join(sorted(unknown))}.")
    cfg = DeployConfig(
        path=path, **{n: _section(n, c, data.get(n, {})) for n, c in SECTIONS.items()}
    )
    base = str(path.parent)
    for key in ("repo_path", "output_dir", "temp_dir", "log_dir"):
        setattr(cfg.local, key, _local(getattr(cfg.local, key), base))
    for key in ("python_executable", "node_executable", "npm_executable", "git_executable"):
        setattr(cfg.local, key, _executable(getattr(cfg.local, key), base))
    _check_release(cfg.release, path)
    _check_build(cfg.build, cfg.local)
    if any(is_unset(host) for host in cfg.safety.forbidden_hosts):
        raise missing_error(["safety.forbidden_hosts (use [] when unused)"], path)
    cfg.safety.forbidden_hosts = [host.strip().lower() for host in cfg.safety.forbidden_hosts]
    for server in (cfg.server_a, cfg.server_c):
        _check_server_basics(server, base, path, cfg.warnings)
    return cfg


def _check_release(release: ReleaseConfig, path: Path) -> None:
    for key in ("prefix", "worker_prefix"):
        value = getattr(release, key)
        if not is_unset(value) and not re.fullmatch(r"[a-z][a-z0-9-]*", value):
            raise ConfigError(f"release.{key} must be lowercase letters, digits and '-'.")
    if PLACEHOLDER_RE.search(release.version) or PLACEHOLDER_RE.search(release.release_type):
        raise missing_error(["release.version", "release.release_type"], path)
    if not 7 <= release.hash_length <= 40:
        raise ConfigError("release.hash_length must be between 7 and 40.")


def _check_build(b: BuildConfig, local: LocalConfig) -> None:
    if not is_unset(b.runner):
        _choice("build.runner", b.runner, ("native", "wsl", "docker"))
    if not 0 <= b.gzip_level <= 9:
        raise ConfigError("build.gzip_level must be between 0 and 9.")
    if b.timeout_seconds <= 0 or b.nuitka_jobs < 0 or local.min_free_mb < 0:
        raise ConfigError(
            "build.timeout_seconds must be positive, and build.nuitka_jobs and "
            "local.min_free_mb cannot be negative."
        )
    if b.max_glibc and not re.fullmatch(r"\d+(\.\d+)*", b.max_glibc):
        raise ConfigError("build.max_glibc must look like '2.39'.")
    reserved = r"--(mode|module|output|include|nofollow|follow|standalone|onefile|report)"
    for arg in b.nuitka_extra_args:
        if not arg.startswith("--") or re.match(reserved, arg):
            raise ConfigError(f"build.nuitka_extra_args entry not allowed: {arg}.")
    for key in b.frontend_env:
        if not VAR_RE.match(key):
            raise ConfigError(f"Invalid variable name in [build.frontend_env]: {key!r}.")


def _check_server_basics(s: ServerConfig, base: str, path: Path, warnings: list) -> None:
    _choice(s.key("transport"), s.transport, ("auto", "openssh", "paramiko"))
    _choice(s.key("strict_host_key_checking"), s.strict_host_key_checking, ("yes",))
    if (
        s.connect_timeout <= 0
        or s.command_timeout <= 0
        or s.transfer_retries < 0
        or s.min_free_mb < 0
    ):
        raise ConfigError(
            f"{s.section}: timeouts must be positive, and transfer_retries and min_free_mb "
            "cannot be negative."
        )
    for key in ("ssh_key_path", "password_file", "known_hosts"):
        setattr(s, key, _local(getattr(s, key), base))
    if s.password:
        check_private_file(path, "Configuration file containing a password:")
        warnings.append(f"{s.key('password')} stores a plaintext password; prefer password_env")
    if not s.validate_runtime:
        warnings.append(
            f"{s.key('validate_runtime')} = false skips runtime validation on the server"
        )
    elif not s.check_model_dependencies:
        warnings.append(f"{s.key('check_model_dependencies')} = false skips the model checks")


# ---------------------------------------------------------------- scoped validation


def _missing(obj, section: str, keys: Iterable[str]) -> list[str]:
    return [f"{section}.{key}" for key in keys if is_unset(getattr(obj, key))]


def _server_missing(s: ServerConfig) -> list[str]:
    keys = SERVER_REQUIRED + (("ssh_key_path",) if s.auth == "key" else ())
    if isinstance(s, ServerCConfig):
        keys += ("venv_dir",)
    return _missing(s, s.section, keys)


def _build_missing(cfg: DeployConfig, components) -> list[str]:
    b = cfg.build
    local_keys = ["python_executable"]
    frontend_linux = "frontend" in components and b.frontend_in_linux
    if "frontend" in components and not frontend_linux:
        local_keys += ["node_executable", "npm_executable"]
    build_keys = ["runner", "linux_python", "linux_work_dir"]
    build_keys += {
        "wsl": ["wsl_distro", "wsl_user", "wsl_mount_root"],
        "docker": ["docker_image", "docker_volume", "docker_cache_dir", "docker_mount_root"],
    }.get(b.runner, [])
    if "backend" in components:
        build_keys.append("wheelhouse")
    if frontend_linux:
        build_keys.append("linux_node_dir")
    return _missing(cfg.local, "local", local_keys) + _missing(b, "build", build_keys)


def validate_run(
    cfg: DeployConfig, server: ServerConfig, *, building: bool, reading_repo: bool, remote: bool
) -> None:
    """Report every missing key for this run at once, then validate the local and build values."""
    components = server.components
    prefixes = ["prefix"] + (["worker_prefix"] if "worker" in components else [])
    missing = _missing(cfg.local, "local", ["log_dir", "output_dir"])
    missing += _missing(cfg.release, "release", prefixes)
    if reading_repo:
        missing += _missing(cfg.local, "local", ["repo_path", "git_executable", "temp_dir"])
    if building:
        missing += _build_missing(cfg, components)
    if remote:
        missing += _server_missing(server)
    if missing:
        raise missing_error(missing, cfg.path)
    if reading_repo and not Path(cfg.local.repo_path).is_dir():
        raise ConfigError(
            f"Repository not found: {cfg.local.repo_path}.", "Verify local.repo_path."
        )
    if building:
        _validate_build_run(cfg, components)
    if remote:
        validate_server(server, cfg.safety.forbidden_hosts)
        other = cfg.server_c if server is cfg.server_a else cfg.server_a
        clashes = {
            "host": (server.host.lower(), server.port) == (other.host.lower(), other.port),
            "expected_hostname": server.expected_hostname.lower()
            == other.expected_hostname.strip().lower(),
        }
        for key, clash in clashes.items():
            _require(
                not clash,
                f"{server.key(key)} names the same host as {other.key(key)}.",
                f"Verify {server.key(key)}. Server A and Server C must be separate hosts.",
                server.name,
            )


def _validate_build_run(cfg: DeployConfig, components) -> None:
    loc, b = cfg.local, cfg.build
    tmp, out = Path(loc.temp_dir).as_posix(), Path(loc.output_dir).as_posix()
    if overlaps(tmp, out):
        raise ConfigError("local.temp_dir and local.output_dir must be separate directories.")
    for folder in ("backend/app", "backend/migrations", "frontend/src", "frontend/public"):
        source = (Path(loc.repo_path) / folder).as_posix()
        if inside(tmp, source) or inside(out, source):
            raise ConfigError("local.temp_dir and local.output_dir cannot be inside the sources.")
    if b.runner == "wsl":
        if not re.fullmatch(r"[\w.-]+", b.wsl_distro) or not USER_RE.match(b.wsl_user):
            raise ConfigError("build.wsl_distro or build.wsl_user is invalid.")
        b.wsl_mount_root = remote_path("build.wsl_mount_root", b.wsl_mount_root, depth=1)
    if "frontend" in components and b.frontend_in_linux:
        if b.runner == "docker":
            raise ConfigError("build.frontend_in_linux is not supported with the Docker runner.")
        b.linux_node_dir = remote_path("build.linux_node_dir", b.linux_node_dir, depth=1)
    if b.runner == "docker":
        _validate_docker(b)
    for key in ("linux_python", "linux_work_dir", "wheelhouse", "worker_linux_python"):
        value = getattr(b, key)
        setattr(b, key, "" if is_unset(value) else remote_path(f"build.{key}", value, depth=1))
    if "backend" not in components:
        b.extra_wheelhouses = [v for v in b.extra_wheelhouses if not is_unset(v)]
    if any(is_unset(v) for v in b.extra_wheelhouses):
        raise missing_error(["build.extra_wheelhouses (use [] when unused)"], cfg.path)
    b.extra_wheelhouses = [
        remote_path("build.extra_wheelhouses", v, depth=1) for v in b.extra_wheelhouses
    ]


def _validate_docker(b: BuildConfig) -> None:
    if not all(
        re.fullmatch(r"[A-Za-z0-9][\w./:@-]*", v) for v in (b.docker_image, b.docker_volume)
    ):
        raise ConfigError("build.docker_image or build.docker_volume is invalid.")
    for key in ("docker_cache_dir", "docker_mount_root"):
        setattr(b, key, remote_path(f"build.{key}", getattr(b, key), depth=1))
    for value in (b.linux_work_dir, b.wheelhouse, b.docker_cache_dir, b.linux_python):
        if not is_unset(value) and overlaps(value, b.docker_mount_root):
            raise ConfigError(
                "build.docker_mount_root must be separate from the other build paths."
            )


def _require(ok, message: str, action: str = "", server: str = "") -> None:
    if not ok:
        raise ConfigError(message, action, server=server)


def validate_server(s: ServerConfig, forbidden: Iterable[str] = ()) -> None:
    """Validate the one server contacted by this run and normalize its paths."""
    if missing := _server_missing(s):
        raise missing_error(missing)
    try:
        _validate_connection(s, forbidden)
        _validate_layout(s)
    except ConfigError as exc:
        exc.server = s.name
        raise


def _validate_connection(s: ServerConfig, forbidden: Iterable[str]) -> None:
    # Checked per server so that a mistake in one section does not block the other command.
    _choice(s.key("auth"), s.auth, ("key", "password", "agent"))
    _require(HOST_RE.match(s.host), f"{s.key('host')} is not a valid host.")
    _require(s.host.lower() not in forbidden, f"{s.host} is listed in safety.forbidden_hosts.")
    _require(
        s.expected_hostname.lower() not in forbidden,
        f"{s.key('expected_hostname')} is listed in safety.forbidden_hosts.",
    )
    _require(USER_RE.match(s.username), f"{s.key('username')} is not a valid username.")
    _require(1 <= s.port <= 65535, f"{s.key('port')} must be between 1 and 65535.")
    for key in ("password_env", "key_passphrase_env", "password_file"):
        if is_unset(getattr(s, key)):
            setattr(s, key, "")
    if s.transport == "openssh":
        _require(
            s.auth != "password" and not s.key_passphrase_env,
            f"{s.key('transport')} = 'openssh' cannot use a password or passphrase.",
            f"Set {s.key('transport')} = 'auto'.",
        )
    for key, used in (("password_env", s.auth == "password"), ("key_passphrase_env", True)):
        var = getattr(s, key)
        if var and used:
            _require(VAR_RE.match(var), f"{s.key(key)} must name an environment variable.")
            _require(
                os.environ.get(var),
                f"Environment variable {var} ({s.key(key)}) is not set.",
                f"Export {var} in this terminal, or clear {s.key(key)}.",
            )
    if s.auth == "key":
        _require(
            Path(s.ssh_key_path).is_file(),
            f"SSH private key not found: {s.ssh_key_path}.",
            f"Verify {s.key('ssh_key_path')} in deploy_config.toml.",
        )
    if s.password_file:
        _require(
            Path(s.password_file).is_file(),
            f"Password file not found: {s.password_file}.",
            f"Verify {s.key('password_file')} in deploy_config.toml.",
        )
    _require(
        Path(s.known_hosts).is_file(),
        f"known_hosts file not found: {s.known_hosts}.",
        f"Connect once with ssh, verify the host key and check {s.key('known_hosts')}.",
    )
    if is_unset(s.ssh_key_path):
        s.ssh_key_path = ""
    _require(
        re.fullmatch(r"(/[A-Za-z0-9._/+-]+|[A-Za-z0-9][A-Za-z0-9._-]*)", s.remote_python),
        f"{s.key('remote_python')} must be a command name or an absolute path.",
    )


def _inside_root(s: ServerConfig, key: str) -> None:
    path = getattr(s, key)
    _require(
        inside(path, s.production_root) and path != s.production_root,
        f"{s.key(key)} ({path}) is outside {s.key('production_root')} ({s.production_root}).",
        "Update the child paths to match production_root, or write them relative to it.",
    )


def _validate_layout(s: ServerConfig) -> None:
    s.production_root = root = remote_path(s.key("production_root"), s.production_root)
    for key in (*MANAGED_DIRS, "shared_dir", "storage_dir", "env_file"):
        setattr(s, key, remote_path(s.key(key), getattr(s, key), root))
    for key in (*MANAGED_DIRS, "shared_dir", "storage_dir", "env_file"):
        _inside_root(s, key)
    managed = {key: getattr(s, key) for key in MANAGED_DIRS}
    for key, path in managed.items():
        for other_key, other in managed.items():
            _require(
                key == other_key or not overlaps(path, other),
                f"{s.key(key)} and {s.key(other_key)} must be separate directories.",
            )
    protected = {key: getattr(s, key) for key in ("shared_dir", "storage_dir", "env_file")}
    if isinstance(s, ServerAConfig):
        _require(not s.venv_dir, f"{s.key('venv_dir')} applies only to server_c.")
    else:
        s.venv_dir = protected["venv_dir"] = remote_path(s.key("venv_dir"), s.venv_dir, root)
        _inside_root(s, "venv_dir")
    s.model_dirs = {
        label: remote_path(s.key(f"model_dirs.{label}"), path, root)
        for label, path in s.model_dirs.items()
    }
    protected.update({f"model_dirs.{label}": path for label, path in s.model_dirs.items()})
    for label, var in s.model_env.items():
        _require(
            label in s.model_dirs and VAR_RE.match(var),
            f"{s.key('model_env.' + label)} needs a matching model_dirs entry and a variable name.",
        )
    for key, path in protected.items():
        _require(not inside(root, path), f"{s.key(key)} cannot contain production_root.")
        for mkey, mpath in managed.items():
            _require(
                not overlaps(mpath, path), f"{s.key(mkey)} overlaps protected path {s.key(key)}."
            )
    _validate_names(s)


def _validate_names(s: ServerConfig) -> None:
    for key in ("required_dependencies", "required_env"):
        for value in getattr(s, key):
            _require(NAME_RE.match(value), f"Invalid entry in {s.key(key)}: {value!r}.")
    if s.release_group:
        _require(USER_RE.match(s.release_group), f"{s.key('release_group')} is invalid.")
    for component, unit in s.services.items():
        _require(
            component in s.components and NAME_RE.match(unit),
            f"[{s.key('services')}] accepts {', '.join(s.components)} mapped to a unit name.",
        )
        if not unit.endswith(".service"):
            s.services[component] = unit + ".service"


def resolve_password(s: ServerConfig, prompt: Callable[[str], str] | None = None) -> Secret:
    """Take the SSH password from the environment, a private file, the config or a prompt."""
    where = f"Set {s.key('password_env')} or {s.key('password_file')} in deploy_config.toml."
    if s.password_env:
        s.password = Secret(os.environ.get(s.password_env, ""))
    elif s.password_file:
        path = Path(s.password_file)
        check_private_file(path, "Password file")
        lines = path.read_text(encoding="utf-8-sig").splitlines()
        s.password = Secret(lines[0] if lines else "")
    elif not s.password:
        if prompt is None:
            _require(
                sys.stdin and sys.stdin.isatty(),
                f"A password is required for {s.name} but no terminal is attached.",
                where,
                s.name,
            )
            prompt = getpass.getpass
        s.password = Secret(prompt(f"SSH password for {s.username}@{s.host} ({s.name}): "))
    _require(
        s.password and "\n" not in s.password.get(),
        f"No usable SSH password was provided for {s.name}.",
        where,
        s.name,
    )
    return s.password
