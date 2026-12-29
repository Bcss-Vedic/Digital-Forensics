"""Terminal reporting, secret redaction and JSON-lines file logging."""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

from .errors import DeployError

COLORS = {"SUCCESS": "32", "WARNING": "33", "FAILED": "31", "ERROR": "1;31", "STAGE": "1;36"}
DETAIL_LINES = 15

PATTERNS = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(-----END [A-Z ]*PRIVATE KEY-----|$)", re.S),
     "<redacted private key>"),
    (re.compile(r"([a-zA-Z][\w+.-]*://[^\s:/@]*):[^\s/]+@"), r"\1:***@"),
    (re.compile(r"(?i)\b([\w-]*(?:password|passwd|secret|token|passphrase|credential|api[_-]?key)"
                r"[\w-]*[\"']?)(\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;}]+)"), r"\1\2***"),
    (re.compile(r"(?i)(bearer\s+)[\w.~+/=-]+"), r"\1***"),
]  # fmt: skip


class Redactor:
    """Masks known secrets and common credential patterns."""

    def __init__(self) -> None:
        self._secrets: set[str] = set()

    def add(self, secret: str | None) -> None:
        """Remember a literal secret."""
        if secret:
            self._secrets.add(secret)

    def __call__(self, text: object) -> str:
        """Return ``text`` with secrets masked."""
        out = str(text)
        for secret in sorted(self._secrets, key=len, reverse=True):
            out = out.replace(secret, "***")
        for pattern, repl in PATTERNS:
            out = pattern.sub(repl, out)
        return out


def human_size(size: float) -> str:
    """Format a byte count."""
    if size < 1024:
        return f"{size:.0f} B"
    for unit in ("KiB", "MiB"):
        size /= 1024
        if size < 1024:
            return f"{size:.1f} {unit}"
    return f"{size / 1024:.1f} GiB"


def human_time(seconds: float) -> str:
    """Format a duration."""
    minutes, secs = divmod(round(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}h{minutes:02d}m{secs:02d}s"
    return f"{minutes}m{secs:02d}s" if minutes else f"{secs}s"


def _supports_color(stream) -> bool:
    if os.environ.get("NO_COLOR") or not getattr(stream, "isatty", lambda: False)():
        return False
    if os.name != "nt":
        return os.environ.get("TERM") != "dumb"
    import ctypes

    try:
        kernel = ctypes.windll.kernel32
        handle = kernel.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if not kernel.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        return bool(kernel.SetConsoleMode(handle, mode.value | 0x0004))
    except (AttributeError, OSError):
        return False


class Reporter:
    """Writes human-readable output to the terminal and structured records to a log file."""

    def __init__(self, stream=None, color: bool | None = None, verbose: bool = False):
        self.stream = stream or sys.stdout
        self.color = _supports_color(self.stream) if color is None else color
        self.tty = bool(getattr(self.stream, "isatty", lambda: False)())
        self.verbose = verbose
        self.redact = Redactor()
        self.log_path: Path | None = None
        self.server = ""
        self.stage_name = ""
        self.commit = ""
        self.stages: list[str] = []
        self.warnings: list[str] = []
        self._log = None
        self._pending: list[str] = []
        self._lock = threading.RLock()
        self._progress_open = False

    # ------------------------------------------------------------ log file

    def open_log(self, directory: Path) -> Path:
        """Create this run's log file and store the records collected so far."""
        directory.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        path, n = directory / f"deploy-{stamp}.jsonl", 0
        while path.exists():
            n += 1
            path = directory / f"deploy-{stamp}-{n}.jsonl"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        self._log = os.fdopen(fd, "w", encoding="utf-8")
        self.log_path = path
        self._log.writelines(self._pending)
        self._pending.clear()
        self._log.flush()
        return path

    def close(self) -> None:
        """Close the log file."""
        if self._log:
            self._log.close()
            self._log = None

    @property
    def log_location(self) -> str:
        """Where the detailed log is, or why there is none."""
        return (
            str(self.log_path) if self.log_path else "none (the run ended before a log was opened)"
        )

    def record(self, level: str, message: str, fields: dict | None = None) -> None:
        """Append one structured record to the log."""
        rec: dict = {"ts": datetime.now(UTC).isoformat(timespec="milliseconds"),
                     "level": level}  # fmt: skip
        if self.server:
            rec["server"] = self.server
        if self.stage_name:
            rec["stage"] = self.stage_name
        rec["message"] = self.redact(message)
        for key, value in (fields or {}).items():
            plain = isinstance(value, (int, float, bool)) or value is None
            rec[key] = value if plain else self.redact(value)
        line = json.dumps(rec) + "\n"
        with self._lock:
            if self._log:
                self._log.write(line)
                self._log.flush()
            elif self.log_path is None:
                self._pending.append(line)

    # ------------------------------------------------------------ terminal

    def _paint(self, level: str, text: str) -> str:
        return f"\033[{COLORS[level]}m{text}\033[0m" if self.color else text

    def write(self, text: str = "") -> None:
        """Print a redacted line, ending any open progress line first."""
        text = self.redact(text)
        with self._lock:
            if self._progress_open:
                self.stream.write("\n")
                self._progress_open = False
            try:
                self.stream.write(text + "\n")
            except UnicodeEncodeError:
                enc = getattr(self.stream, "encoding", None) or "ascii"
                self.stream.write(text.encode(enc, "replace").decode(enc) + "\n")
            self.stream.flush()

    def plan(self, stages: list[str]) -> None:
        """Declare the stages of this run."""
        self.stages = stages

    def stage(self, title: str) -> None:
        """Announce the start of a stage."""
        self.stage_name = title
        step = self.stages.index(title) + 1
        self.record("STAGE", title, {"step": step})
        self.write("\n" + self._paint("STAGE", f"[{step}/{len(self.stages)}] {title}"))

    def _emit(self, level: str, message: str, fields: dict) -> None:
        self.record(level, message, fields)
        tag = self._paint(level, f"[{level}]") if level in COLORS else "         "
        self.write(f"  {tag:<9} {message}".replace("\n", "\n" + " " * 12))

    def info(self, message: str, **fields) -> None:
        """Show neutral information."""
        self._emit("INFO", message, fields)

    def success(self, message: str, **fields) -> None:
        """Show a successful step."""
        self._emit("SUCCESS", message, fields)

    def warning(self, message: str, **fields) -> None:
        """Show and remember a warning."""
        self.warnings.append(self.redact(message))
        self._emit("WARNING", message, fields)

    def failed(self, message: str, **fields) -> None:
        """Show a failed step."""
        self._emit("FAILED", message, fields)

    def debug(self, message: str, **fields) -> None:
        """Log detail, and show it only with --verbose."""
        self.record("DEBUG", message, fields)
        if self.verbose:
            self.write(f"            {message}")

    def banner(self, level: str, text: str, **fields) -> None:
        """Print a ``LEVEL: text`` line."""
        self.record(level, text, fields)
        self.write(f"{self._paint(level, level + ':')} {text}")

    def error(self, exc: DeployError, code: int) -> None:
        """Print an actionable failure report."""
        self.write()
        sep = "\n" if "\n" in exc.message else " "
        self.banner("ERROR", f"{exc.message}{sep}{exc.action}", exit_code=code, detail=exc.detail)
        detail = exc.detail.strip().splitlines()
        if detail:
            shown = detail[-DETAIL_LINES:]
            prefix = "" if len(shown) == len(detail) else f" (last {len(shown)} lines)"
            self.write(f"  Details{prefix}:\n    " + "\n    ".join(shown))
        self.table([
            ("Operation", self.stage_name or "Command line"),
            ("Server", exc.server or self.server or "none selected"),
            ("Exit code", str(code)),
            ("Log", self.log_location),
        ])  # fmt: skip

    def table(self, rows: list[tuple[str, str]], title: str = "", level: str = "STAGE") -> None:
        """Print aligned label and value pairs."""
        if title:
            self.write("\n" + self._paint(level, f"===== {title} ====="))
        for label, value in rows:
            self.write(f"  {label + ':':<22}{value}")
            if title:
                self.record("SUMMARY", f"{label}: {value}")

    def progress(self, label: str, total: int) -> Progress:
        """Create a transfer progress indicator."""
        return Progress(self, label, total)

    def heartbeat(self, label: str, interval: float = 30.0) -> Heartbeat:
        """Create an elapsed-time indicator for a long operation."""
        return Heartbeat(self, label, interval)

    def inplace(self, text: str, final: bool) -> None:
        """Rewrite the current line on an interactive terminal."""
        with self._lock:
            self.stream.write("\r" + text + "   " + ("\n" if final else ""))
            self.stream.flush()
            self._progress_open = not final


class Progress:
    """Throttled transfer progress."""

    def __init__(self, rep: Reporter, label: str, total: int):
        self.rep, self.label, self.total = rep, label, max(total, 1)
        self.start = time.monotonic()
        self.last_time, self.last_pct = 0.0, -25

    def update(self, done: int) -> None:
        """Report ``done`` bytes transferred."""
        now, final = time.monotonic(), done >= self.total
        pct = min(100, done * 100 // self.total)
        too_soon = now - self.last_time < 0.2 if self.rep.tty else pct - self.last_pct < 25
        if too_soon and not final:
            return
        self.last_time = now
        rate = done / max(now - self.start, 1e-6)
        text = f"            {self.label}: {pct:3d}%  {human_size(done)} / {human_size(self.total)}"
        text += f"  ({human_size(rate)}/s)"
        if final or pct - self.last_pct >= 10:
            self.last_pct = pct
            self.rep.record("PROGRESS", self.label, {"percent": pct, "bytes": done})
        if self.rep.tty:
            self.rep.inplace(text, final)
        else:
            self.rep.write(text)


class Heartbeat:
    """Prints elapsed time while a long, quiet operation runs."""

    def __init__(self, rep: Reporter, label: str, interval: float):
        self.rep, self.label, self.interval = rep, label, interval
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        start = time.monotonic()
        while not self._stop.wait(self.interval):
            self.rep.info(f"{self.label} ... {human_time(time.monotonic() - start)} elapsed")

    def __enter__(self) -> Heartbeat:
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        self._thread.join()
