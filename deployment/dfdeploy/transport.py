"""SSH transports: system OpenSSH for keys and Paramiko (with SFTP) for passwords."""

from __future__ import annotations

import contextlib
import importlib.util
import logging
import os
import shlex
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .config import ServerConfig, resolve_password
from .errors import AuthError, ConfigError, SSHError, TransferError
from .reporting import Reporter

CHUNK_SIZE = 1 << 20
ProgressCallback = Callable[[int], None]


@dataclass
class Result:
    """Outcome of one remote command."""

    code: int
    out: str
    err: str


def connection_error(s: ServerConfig, detail: str) -> SSHError:
    """Translate a low-level SSH failure into an actionable error."""
    low = detail.lower()
    if any(t in low for t in ("host key verification failed", "identification has changed",
                              "badhostkey", "not found in known_hosts")):  # fmt: skip
        return SSHError(
            f"The host key of {s.name} ({s.host}) is unknown or has changed.",
            f"Verify the fingerprint with the administrator and update {s.key('known_hosts')}.",
            detail,
            s.name,
        )
    if "unprotected private key" in low or "bad permissions" in low:
        return AuthError(
            f"OpenSSH refused the private key for {s.name} because others can read it.",
            f"Restrict permissions on the file named by {s.key('ssh_key_path')}.",
            detail,
            s.name,
        )
    if "passphrase" in low or "passwordrequired" in low:
        return AuthError(
            f"The private key for {s.name} needs a passphrase.",
            f"Load it into ssh-agent or set {s.key('key_passphrase_env')}.",
            detail,
            s.name,
        )
    if any(t in low for t in ("permission denied", "authentication failed",
                              "authenticationexception", "too many authentication")):  # fmt: skip
        credential = {"password": "password", "key": "ssh_key_path"}.get(s.auth)
        keys = f"{s.key('username')} and {s.key(credential)}" if credential else s.key("username")
        extra = " Load your key into ssh-agent." if s.auth == "agent" else ""
        source = "password_env" if s.password_env else "password_file" if s.password_file else ""
        if s.auth == "password" and source:
            keys = f"{s.key('username')} and the password supplied through {s.key(source)}"
        return AuthError(
            f"{s.name} authentication failed.",
            f"Verify {keys} in deploy_config.toml.{extra}",
            detail,
            s.name,
        )
    return SSHError(
        f"Cannot connect to {s.name} at {s.host}:{s.port}.",
        f"Check the network and verify {s.key('host')} and {s.key('port')} in deploy_config.toml.",
        detail,
        s.name,
    )


def upload_command(remote: str) -> str:
    """Shell command that stores standard input at ``remote`` inside this run's staging area."""
    quoted = shlex.quote(remote)
    return f"umask 077; rm -f {quoted}; cat > {quoted}"


def ssh_base(s: ServerConfig) -> list[str]:
    """Build the non-interactive OpenSSH argument list."""
    cmd = ["ssh"]
    if s.auth == "key":
        cmd += ["-i", s.ssh_key_path, "-o", "IdentitiesOnly=yes"]
    options = (
        "BatchMode=yes",
        f"ConnectTimeout={s.connect_timeout}",
        "StrictHostKeyChecking=yes",
        "ServerAliveInterval=15",
        "ServerAliveCountMax=4",
        f'UserKnownHostsFile="{Path(s.known_hosts).as_posix()}"',
    )
    cmd += ["-p", str(s.port), "-T"]
    for option in options:
        cmd += ["-o", option]
    return cmd + [f"{s.username}@{s.host}"]


class OpenSSHTransport:
    """Key or agent authentication through the system ``ssh`` client."""

    def __init__(self, s: ServerConfig, rep: Reporter, runner: Callable = subprocess.run):
        self.s, self.rep, self._run = s, rep, runner
        self.base = ssh_base(s)

    def connect(self) -> None:
        """Confirm that a remote command can run."""
        if self._run is subprocess.run and not shutil.which("ssh"):
            raise SSHError(
                "The OpenSSH client 'ssh' was not found on PATH.",
                f"Install OpenSSH, or install Paramiko and set {self.s.key('transport')} = "
                "'paramiko'.",
                server=self.s.name,
            )
        if (
            "df-deploy-ok"
            not in self.run("echo df-deploy-ok", timeout=self.s.connect_timeout + 20).out
        ):
            raise SSHError(f"{self.s.name} gave an unexpected SSH response.")

    def run(self, command: str, data: bytes = b"", timeout: int | None = None) -> Result:
        """Run one remote command."""
        try:
            r = self._run(
                self.base + [command],
                input=data,
                capture_output=True,
                timeout=timeout or self.s.command_timeout,
            )
        except subprocess.TimeoutExpired:
            raise SSHError(
                f"The command on {self.s.name} timed out.",
                f"Check the server, or raise {self.s.key('command_timeout')} in deploy_config.toml.",
            ) from None
        except OSError as exc:
            raise SSHError(f"Cannot run the OpenSSH client: {exc}.") from None
        res = _result(r.returncode, r.stdout, r.stderr)
        if res.code == 255 and "DFAGENT " not in res.out:
            raise connection_error(self.s, self.rep.redact(res.err.strip()[-500:]))
        return res

    def upload(self, local: Path, remote: str, progress: ProgressCallback) -> None:
        """Stream a file into the remote staging directory."""
        with tempfile.TemporaryFile() as errf, open(local, "rb") as f:
            proc = subprocess.Popen(
                self.base + [upload_command(remote)],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=errf,
            )
            sent = 0
            try:
                with contextlib.suppress(OSError):  # the exit code below reports the failure
                    while chunk := f.read(CHUNK_SIZE):
                        proc.stdin.write(chunk)
                        sent += len(chunk)
                        progress(sent)
                with contextlib.suppress(OSError):
                    proc.stdin.close()
                code = proc.wait(timeout=300)
            except BaseException as exc:
                proc.kill()
                if isinstance(exc, subprocess.TimeoutExpired):
                    raise TransferError(f"The upload to {self.s.name} stalled.") from None
                raise
            errf.seek(0)
            err = self.rep.redact(errf.read().decode("utf-8", "replace").strip()[-300:])
        if code != 0 or sent != Path(local).stat().st_size:
            raise TransferError(
                f"The upload of {Path(local).name} to {self.s.name} was interrupted after "
                f"{sent} bytes.",
                detail=err or f"exit code {code}",
            )

    def close(self) -> None:
        """Nothing is held open between commands."""


def _result(code: int, out: bytes, err: bytes) -> Result:
    return Result(code, out.decode("utf-8", "replace"), err.decode("utf-8", "replace"))


def _describe(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}"


def _ssh_errors() -> tuple[type[Exception], ...]:
    """Exceptions that Paramiko and the socket layer raise."""
    base = (OSError, EOFError, ValueError)
    try:
        import paramiko
    except ImportError:
        return base
    return (*base, paramiko.SSHException)


class ParamikoTransport:
    """Password or passphrase authentication through Paramiko, with SFTP uploads."""

    def __init__(self, s: ServerConfig, rep: Reporter, client_factory: Callable | None = None):
        self.s, self.rep = s, rep
        self._factory, self.client = client_factory, None
        self._errors = _ssh_errors()

    def _new_client(self):
        if self._factory:
            return self._factory()
        try:
            import paramiko
        except ImportError:
            raise ConfigError(
                f"Paramiko is required to connect to {self.s.name}.",
                "Run 'pip install -r deployment/requirements.txt', then run the command again.",
            ) from None
        logging.getLogger("paramiko").setLevel(logging.CRITICAL)
        client = paramiko.SSHClient()
        client.load_host_keys(self.s.known_hosts)
        client.set_missing_host_key_policy(paramiko.RejectPolicy())
        return client

    def connect(self) -> None:
        """Open and authenticate a session."""
        s = self.s
        options = {
            "hostname": s.host,
            "port": s.port,
            "username": s.username,
            "timeout": s.connect_timeout,
            "banner_timeout": s.connect_timeout * 2,
            "auth_timeout": s.connect_timeout * 2,
            "allow_agent": s.auth == "agent",
            "look_for_keys": s.auth == "agent",
        }
        if s.auth == "password":
            options["password"] = resolve_password(s).get()
            self.rep.redact.add(options["password"])
        elif s.auth == "key":
            options["key_filename"] = s.ssh_key_path
            if s.key_passphrase_env:
                options["passphrase"] = os.environ.get(s.key_passphrase_env)
                self.rep.redact.add(options["passphrase"])
        try:
            self.client = self._new_client()
            self.client.connect(**options)
            self.client.get_transport().set_keepalive(15)
        except self._errors as exc:
            self.close()
            raise connection_error(s, self.rep.redact(_describe(exc))) from None

    def _ensure(self) -> None:
        transport = self.client.get_transport() if self.client else None
        if transport is None or not transport.is_active():
            self.close()
            self.connect()

    def run(self, command: str, data: bytes = b"", timeout: int | None = None) -> Result:
        """Run one remote command, reconnecting first if the session dropped."""
        self._ensure()
        try:
            stdin, stdout, stderr = self.client.exec_command(
                command, timeout=timeout or self.s.command_timeout
            )
            errbuf: list[bytes] = []
            reader = threading.Thread(target=lambda: errbuf.append(stderr.read()), daemon=True)
            reader.start()
            if data:
                with contextlib.suppress(OSError):  # an early exit shows up in the result
                    stdin.write(data)
                    stdin.flush()
            stdin.channel.shutdown_write()
            out = stdout.read()
            code = stdout.channel.recv_exit_status()
            reader.join(30)
        except self._errors as exc:
            self.close()
            raise SSHError(
                f"The SSH command on {self.s.name} failed.",
                detail=self.rep.redact(_describe(exc)),
            ) from None
        if code < 0:
            self.close()
            raise SSHError(f"The SSH connection to {self.s.name} dropped.")
        return _result(code, out, b"".join(errbuf))

    def upload(self, local: Path, remote: str, progress: ProgressCallback) -> None:
        """Upload a file over SFTP into the remote staging directory."""
        sftp = None
        try:
            self._ensure()
            sftp = self.client.open_sftp()
            sftp.get_channel().settimeout(300)
            sftp.put(str(local), remote, callback=lambda done, _total: progress(done), confirm=True)
        except (*self._errors, SSHError) as exc:
            raise TransferError(
                f"The upload of {Path(local).name} to {self.s.name} was interrupted.",
                detail=self.rep.redact(_describe(exc)),
            ) from None
        finally:
            if sftp:
                with contextlib.suppress(*self._errors):
                    sftp.close()

    def close(self) -> None:
        """Close the session."""
        if self.client:
            with contextlib.suppress(*self._errors):
                self.client.close()
            self.client = None


def make_transport(s: ServerConfig, rep: Reporter) -> OpenSSHTransport | ParamikoTransport:
    """Pick the transport that suits the configured authentication."""
    kind = s.transport
    if kind == "auto":
        needs_secret = s.auth == "password" or s.key_passphrase_env
        fallback = not shutil.which("ssh") and importlib.util.find_spec("paramiko")
        kind = "paramiko" if needs_secret or fallback else "openssh"
    rep.redact.add(s.password.get())
    return ParamikoTransport(s, rep) if kind == "paramiko" else OpenSSHTransport(s, rep)
