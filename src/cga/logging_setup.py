"""Logging: console plus a rotating file, with secrets scrubbed from every line."""

from __future__ import annotations

import logging
import os
import re
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

_SECRET_ENV_KEYS = ("GOOGLE_API_KEY", "BUFFER_API_KEY")
# Google API keys, bearer tokens and key=value pairs, in case one arrives inside
# an error message from a provider.
_GOOGLE_KEY = re.compile(r"AIza[0-9A-Za-z_\-]{20,}")
_BEARER = re.compile(r"(?i)(bearer\s+)[0-9A-Za-z._\-]{12,}")
_KEY_VALUE = re.compile(r"(?i)((?:api[_-]?key|access[_-]?token|key)=)[^&\s\"']{8,}")


class RedactSecrets(logging.Filter):
    """Replace known secret values and secret-shaped strings with a marker."""

    def __init__(self) -> None:
        super().__init__()
        self._literals = [v for k in _SECRET_ENV_KEYS if (v := os.environ.get(k)) and len(v) >= 8]

    def add_literal(self, value: str | None) -> None:
        if value and len(value) >= 8 and value not in self._literals:
            self._literals.append(value)

    def scrub(self, text: str) -> str:
        for literal in self._literals:
            text = text.replace(literal, "[redacted]")
        text = _GOOGLE_KEY.sub("[redacted]", text)
        text = _BEARER.sub(r"\1[redacted]", text)
        text = _KEY_VALUE.sub(r"\1[redacted]", text)
        return text

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = self.scrub(record.getMessage())
        record.args = None
        return True


_redactor = RedactSecrets()


class _ConsoleHandler(logging.StreamHandler):
    """Writes to whatever sys.stderr is at the time of the call, not the stream
    that existed at start-up (which may since have been replaced or closed)."""

    def __init__(self) -> None:
        super().__init__(sys.stderr)

    @property  # type: ignore[override]
    def stream(self):
        return sys.stderr

    @stream.setter
    def stream(self, _value) -> None:
        pass


class _SkipConsole(logging.Filter):
    """Records logged with extra={"console": False} go to the file only. The CLI
    uses this for errors it already prints in a friendlier form."""

    def filter(self, record: logging.LogRecord) -> bool:
        return getattr(record, "console", True)


def redact(text: str) -> str:
    """Scrub secrets from any string that is about to be shown or stored."""
    return _redactor.scrub(text)


def setup_logging(logs_dir: Path, level: str = "INFO", secrets: tuple[str | None, ...] = ()) -> None:
    """Idempotent: calling twice does not duplicate handlers."""
    for secret in secrets:
        _redactor.add_literal(secret)

    root = logging.getLogger("cga")
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    root.propagate = False
    if root.handlers:
        return

    console = _ConsoleHandler()
    console.setLevel(logging.WARNING)  # the CLI prints its own progress lines
    console.setFormatter(logging.Formatter("%(levelname)s  %(message)s"))
    console.addFilter(_redactor)
    console.addFilter(_SkipConsole())
    root.addHandler(console)

    try:
        logs_dir.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            logs_dir / "cga.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8"
        )
        file_handler.setFormatter(
            logging.Formatter("%(asctime)s  %(levelname)-7s  %(name)s  %(message)s")
        )
        file_handler.addFilter(_redactor)
        root.addHandler(file_handler)
    except OSError as exc:  # read-only folder: keep going with console only
        root.warning("Could not open the log file in %s: %s", logs_dir, exc)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"cga.{name}")
