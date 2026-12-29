"""Client for the in-memory remote agent."""

from __future__ import annotations

import base64
import json
import shlex
import zlib
from pathlib import Path

from .config import ServerConfig
from .errors import (
    AuthError,
    ChecksumError,
    ConnectionLostError,
    DeployError,
    RemoteError,
    SSHError,
)
from .reporting import Reporter
from .transport import OpenSSHTransport, ParamikoTransport

HERE = Path(__file__).resolve().parent
MARKER = b"DFDEPLOY-PAYLOAD:"
BOOT = (
    "import sys,zlib,base64,json;d=sys.stdin.buffer.read();"
    "i=d.index(b'DFDEPLOY-PAYLOAD:');src,p=json.loads(zlib.decompress(base64.b64decode(d[i+17:])));"
    "g={'__name__':'dfagent'};exec(src,g);g['agent_main'](p)"
)
REMOTE_ERRORS: dict[str, type[DeployError]] = {"checksum": ChecksumError}


def agent_source() -> str:
    """Return the source executed on the server."""
    return (HERE / "agent.py").read_text(encoding="utf-8")


def encode(source: str, ctx: dict, op: str, args: dict) -> bytes:
    """Pack the agent and one request for standard input."""
    blob = json.dumps([source, {"ctx": ctx, "op": op, "args": args}]).encode()
    return MARKER + base64.b64encode(zlib.compress(blob))


class Remote:
    """Calls agent operations on one server as the unprivileged SSH user."""

    def __init__(self, transport: OpenSSHTransport | ParamikoTransport, cfg: ServerConfig,
                 rep: Reporter):  # fmt: skip
        self.transport, self.cfg, self.rep = transport, cfg, rep
        self.ctx: dict = {}
        self.source = agent_source()
        self.command = f"{shlex.quote(cfg.remote_python)} -I -c {shlex.quote(BOOT)}"

    def call(self, op: str, /, cmd_timeout: int | None = None, **args) -> dict:
        """Run an operation and return its data or raise the matching ``DeployError``."""
        self.rep.debug(f"remote {op}", op=op)
        data = encode(self.source, self.ctx, op, args)
        try:
            result = self.transport.run(
                self.command, data, timeout=cmd_timeout or self.cfg.command_timeout
            )
        except AuthError:
            raise
        except SSHError as exc:
            raise ConnectionLostError(exc.message, exc.action, exc.detail, self.cfg.name) from None
        line = next(
            (ln for ln in reversed(result.out.splitlines()) if ln.startswith("DFAGENT ")), ""
        )
        output = self.rep.redact((result.err or result.out).strip()[-800:])
        if not line:
            if result.code in (126, 127):
                raise RemoteError(
                    f"Python '{self.cfg.remote_python}' could not be run on {self.cfg.name}.",
                    f"Verify {self.cfg.key('remote_python')} in deploy_config.toml.",
                    output,
                    self.cfg.name,
                )
            raise ConnectionLostError(
                f"{self.cfg.name} returned no result for '{op}' (exit {result.code}).",
                f"Check the connection and confirm that {self.cfg.key('remote_python')} is "
                "Python 3.12, then inspect the target with --preflight.",
                output,
                self.cfg.name,
            )
        try:
            reply = json.loads(line[8:])
        except ValueError:
            raise ConnectionLostError(
                f"{self.cfg.name} returned a truncated result for '{op}'."
            ) from None
        if reply["ok"]:
            return reply["data"]
        error = REMOTE_ERRORS.get(reply.get("kind", ""), RemoteError)
        raise error(
            self.rep.redact(reply["error"]),
            self.rep.redact(reply.get("action", "")),
            self.rep.redact(reply.get("detail", "")),
            self.cfg.name,
        )
