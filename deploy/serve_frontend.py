"""Serve a generated frontend dist directory and proxy /api to the backend."""

from __future__ import annotations

import argparse
import http.client
import math
import mimetypes
import os
import re
import select
import socket
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

# Long LLM investigations can run for many minutes; this is an upper bound, not a target.
DEFAULT_PROXY_TIMEOUT = 1800.0
MAX_PROXY_TIMEOUT = 86400.0
CONNECT_TIMEOUT = 10.0
CLIENT_IO_TIMEOUT = 60.0
STREAM_CHUNK = 64 * 1024

# Matches the backend limit for video frame uploads, including multipart overhead.
FRAME_UPLOAD_LIMIT = 32 * 1024 * 1024 + 64 * 1024
_FRAME_UPLOAD_PATH = re.compile(r"/transfer/cases/[^/]+/media/[^/]+/frames/[^/]+/?$")


def parse_proxy_timeout(value: str | float) -> float:
    """Validate the configured upper bound for one proxied request."""
    try:
        timeout = float(value)
    except (TypeError, ValueError) as exc:
        raise argparse.ArgumentTypeError(f"invalid proxy timeout: {value!r}") from exc
    if not math.isfinite(timeout) or not 0 < timeout <= MAX_PROXY_TIMEOUT:
        raise argparse.ArgumentTypeError(
            f"proxy timeout must be greater than 0 and at most {MAX_PROXY_TIMEOUT:g} seconds"
        )
    return timeout


class _RequestTooLarge(Exception):
    pass


class _UpstreamGuard:
    """Abort the upstream connection on deadline expiry or client disconnect."""

    def __init__(self, client: socket.socket, upstream: socket.socket, deadline: float) -> None:
        self.client = client
        self.upstream = upstream
        self.deadline = deadline
        self.reason: str | None = None
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._run, name="proxy-guard", daemon=True)

    def __enter__(self) -> "_UpstreamGuard":
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._done.set()
        self._thread.join()

    def _abort(self, reason: str) -> None:
        self.reason = reason
        try:
            self.upstream.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def _run(self) -> None:
        watch_client = True
        while not self._done.is_set():
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                self._abort("timeout")
                return
            interval = min(0.2, remaining)
            if not watch_client:
                self._done.wait(interval)
                continue
            try:
                readable, _, _ = select.select([self.client], [], [], interval)
                if not readable or self._done.is_set():
                    continue
                if self.client.recv(1, socket.MSG_PEEK) == b"":
                    self._abort("disconnect")
                    return
                watch_client = False
            except (OSError, ValueError):
                if not self._done.is_set():
                    self._abort("disconnect")
                return


class FrontendHandler(SimpleHTTPRequestHandler):
    """Static file handler with SPA fallback and API reverse proxy."""

    dist_dir: Path
    backend_host: str
    backend_port: int
    proxy_timeout: float = DEFAULT_PROXY_TIMEOUT
    frame_upload_limit: int = FRAME_UPLOAD_LIMIT

    def translate_path(self, path: str) -> str:
        relative = urlsplit(path).path.lstrip("/")
        candidate = (self.dist_dir / relative).resolve()
        try:
            candidate.relative_to(self.dist_dir.resolve())
        except ValueError:
            return str(self.dist_dir / "index.html")
        if candidate.is_file():
            return str(candidate)
        return str(self.dist_dir / "index.html")

    def do_GET(self) -> None:  # noqa: N802
        if self.path.startswith("/api"):
            self._proxy()
            return
        super().do_GET()

    def do_POST(self) -> None:  # noqa: N802
        self._proxy()

    def do_PUT(self) -> None:  # noqa: N802
        self._proxy()

    def do_PATCH(self) -> None:  # noqa: N802
        self._proxy()

    def do_DELETE(self) -> None:  # noqa: N802
        self._proxy()

    def do_OPTIONS(self) -> None:  # noqa: N802
        if self.path.startswith("/api"):
            self._proxy()
            return
        self.send_response(204)
        self.end_headers()

    def _is_frame_upload(self) -> bool:
        return self.command == "PUT" and bool(
            _FRAME_UPLOAD_PATH.search(unquote(urlsplit(self.path).path))
        )

    def _read_frame_upload(self) -> bytes:
        """Read a frame upload body, enforcing the limit for sized and chunked requests."""
        limit = self.frame_upload_limit
        declared = self.headers.get("Content-Length")
        encoding = (self.headers.get("Transfer-Encoding") or "").strip().lower()
        if encoding:
            if encoding != "chunked" or declared is not None:
                raise ValueError("unsupported transfer encoding")
            body = bytearray()
            while True:
                line = self.rfile.readline(1024)
                size_text = line.split(b";", 1)[0].strip()
                if not line.endswith(b"\n") or not re.fullmatch(rb"[0-9a-fA-F]{1,16}", size_text):
                    raise ValueError("invalid chunk size")
                size = int(size_text, 16)
                if size == 0:
                    while True:
                        trailer = self.rfile.readline(8192)
                        if trailer in (b"\r\n", b"\n"):
                            return bytes(body)
                        if not trailer.endswith(b"\n"):
                            raise ValueError("invalid chunk trailer")
                if len(body) + size > limit:
                    raise _RequestTooLarge()
                chunk = self.rfile.read(size)
                if len(chunk) != size or self.rfile.read(2) != b"\r\n":
                    raise ValueError("truncated chunk")
                body.extend(chunk)
        if declared is None:
            return b""
        if not declared.strip().isdigit():
            raise ValueError("invalid content length")
        length = int(declared)
        if length > limit:
            raise _RequestTooLarge()
        body = self.rfile.read(length)
        if len(body) != length:
            raise ValueError("truncated body")
        return body

    def _gateway_error(self, code: int, message: str) -> None:
        self.close_connection = True
        try:
            self.send_error(code, message)
        except OSError:
            pass

    def _proxy(self) -> None:
        deadline = time.monotonic() + self.proxy_timeout
        self.connection.settimeout(min(CLIENT_IO_TIMEOUT, self.proxy_timeout))
        frame_upload = self._is_frame_upload()
        try:
            if frame_upload:
                body = self._read_frame_upload() or None
            else:
                length = int(self.headers.get("Content-Length", "0") or 0)
                body = self.rfile.read(length) if length else None
        except _RequestTooLarge:
            self._gateway_error(413, "Content Too Large")
            return
        except ValueError:
            self._gateway_error(400, "Bad Request")
            return
        except TimeoutError:
            self._gateway_error(408, "Request Timeout")
            return
        except OSError:
            self.close_connection = True
            return

        connection = http.client.HTTPConnection(
            self.backend_host, self.backend_port, timeout=min(CONNECT_TIMEOUT, self.proxy_timeout)
        )
        skipped = {"host", "content-length"} | ({"transfer-encoding"} if frame_upload else set())
        headers = {key: value for key, value in self.headers.items() if key.lower() not in skipped}
        response = None
        guard = None
        started = False
        try:
            connection.connect()
            upstream = connection.sock
            upstream.settimeout(self.proxy_timeout)
            guard = _UpstreamGuard(self.connection, upstream, deadline)
            with guard:
                connection.request(self.command, self.path, body=body, headers=headers)
                response = connection.getresponse()
                if guard.reason:
                    raise ConnectionAbortedError(guard.reason)
                self.send_response(response.status)
                for key, value in response.getheaders():
                    if key.lower() not in {"transfer-encoding", "connection"}:
                        self.send_header(key, value)
                self.end_headers()
                started = True
                while True:
                    chunk = response.read1(STREAM_CHUNK)
                    if guard.reason:
                        raise ConnectionAbortedError(guard.reason)
                    if not chunk:
                        break
                    try:
                        self.wfile.write(chunk)
                    except OSError:
                        self.close_connection = True
                        return
                if response.length:
                    raise http.client.IncompleteRead(b"", response.length)
        except (OSError, http.client.HTTPException, ValueError) as exc:
            reason = guard.reason if guard else None
            self.close_connection = True
            if started or reason == "disconnect":
                return
            if reason == "timeout" or isinstance(exc, TimeoutError):
                self._gateway_error(504, "Gateway Timeout")
            else:
                self._gateway_error(502, "Bad Gateway")
        finally:
            if response is not None:
                response.close()
            connection.close()

    def log_message(self, format: str, *args) -> None:  # noqa: A003
        return


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve generated frontend artifacts")
    parser.add_argument("--dist", required=True)
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=5173)
    parser.add_argument("--backend-host", default="127.0.0.1")
    parser.add_argument("--backend-port", type=int, default=8000)
    parser.add_argument(
        "--proxy-timeout",
        type=parse_proxy_timeout,
        default=os.environ.get("FRONTEND_PROXY_TIMEOUT_SECONDS", DEFAULT_PROXY_TIMEOUT),
        help="upper bound in seconds for one proxied API request",
    )
    args = parser.parse_args()

    dist_dir = Path(args.dist).resolve()
    if not (dist_dir / "index.html").is_file():
        raise SystemExit(f"Frontend dist is missing index.html: {dist_dir}")

    mimetypes.add_type("application/javascript", ".js")
    FrontendHandler.dist_dir = dist_dir
    FrontendHandler.backend_host = args.backend_host
    FrontendHandler.backend_port = args.backend_port
    FrontendHandler.proxy_timeout = args.proxy_timeout
    server = ThreadingHTTPServer((args.host, args.port), FrontendHandler)
    server.serve_forever()


if __name__ == "__main__":
    main()
