from __future__ import annotations

import logging
import os
import re
import stat
import threading
from collections import deque
from contextlib import ExitStack
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Iterator
from uuid import uuid4


TERMINAL_LEVEL = logging.WARNING
CONSOLE_LOG_LEVEL_ENV = "CAMERAQ_CONSOLE_LOG_LEVEL"


def _console_log_level() -> int:
    configured = os.environ.get(CONSOLE_LOG_LEVEL_ENV, "").strip().upper()
    if not configured:
        return TERMINAL_LEVEL
    level = logging.getLevelNamesMapping().get(configured)
    return level if isinstance(level, int) else TERMINAL_LEVEL


def configure_terminal_logging() -> logging.Logger:
    """Configure quiet console logging before the full runtime is available."""
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    logging.getLogger("picamera2").setLevel(logging.WARNING)
    logger = logging.getLogger("cameraq")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    terminal_handler = next(
        (
            handler
            for handler in logger.handlers
            if getattr(handler, "cameraq_terminal", False)
        ),
        None,
    )
    if terminal_handler is None:
        handler = logging.StreamHandler()
        handler.cameraq_terminal = True
        handler.setFormatter(
            logging.Formatter(
                "%(asctime)s %(levelname)s %(name)s %(message)s",
                "%Y-%m-%dT%H:%M:%S%z",
            )
        )
        logger.addHandler(handler)
        terminal_handler = handler
    terminal_handler.setLevel(_console_log_level())
    return logger


# The browser sees only sanitized application diagnostics. Leave the original
# files intact for the operator, including any damaged bytes after a power loss.
_SENSITIVE = re.compile(
    r"(?i)\b(?:authorization|cookie|set-cookie|bearer|basic\s+[a-z0-9+/=]{12,}|"
    r"password|passwd|passphrase|psk|secret|(?:access[_-]?)?token|api[_-]?key|"
    r"private[_ -]?key|(?:refresh|access|auth|id)[_-]token|client[_-]secret|wifi[_-]password)\b|://[^\s/]+@|(?:password|secret|token|api_key)\s*[:=]"
)
_RECORD = re.compile(
    r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d{4}) (\w+) (cameraq[.\w]*) (.*)$"
)


def browser_text(text: str) -> str:
    text = text.replace("\x00", "")
    # Preserve application filenames and line numbers without home directories.
    text = re.sub(r'/(?:[^/\s"]+/)*src/cameraq/', 'src/cameraq/', text)
    text = re.sub(r'(?<![\w/])/(?:home|Users|etc|tmp|var|opt|root|usr)/[^\s"\']+', '[local path]', text)
    clean = []
    for line in text.split("\n"):
        if _SENSITIVE.search(line):
            record = _RECORD.match(line)
            prefix = line[:record.start(4)] if record else ""
            line = prefix + "[sensitive diagnostic omitted]"
        clean.append(line)
    return "\n".join(clean)


class BrowserLogHandler(logging.Handler):
    def __init__(self, capacity: int = 1000) -> None:
        super().__init__()
        self._entries: deque[dict[str, Any]] = deque(maxlen=capacity)
        self._entries_lock = threading.Lock()

    def emit(self, record: logging.LogRecord) -> None:
        entry = {
            "timestamp": datetime.fromtimestamp(record.created).astimezone().isoformat(timespec="seconds"),
            "level": record.levelname,
            "source": record.name.removeprefix("cameraq.") or "cameraq",
            "message": browser_text(self.format(record)),
        }
        self.append(entry)

    def append(self, entry: dict[str, Any]) -> None:
        with self._entries_lock:
            self._entries.append(dict(entry, id=uuid4().hex))

    def recent(self, limit: int) -> list[dict[str, Any]]:
        with self._entries_lock:
            return list(self._entries)[-limit:]

    def clear(self) -> None:
        with self._entries_lock:
            self._entries.clear()


class LoggingService:
    def __init__(self, log_path: Path) -> None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        self.browser_handler = BrowserLogHandler()
        self.logger = logging.getLogger("cameraq")
        self.logger.setLevel(logging.INFO)
        self.logger.propagate = False

        for handler in list(self.logger.handlers):
            self.logger.removeHandler(handler)
            handler.close()

        message_formatter = logging.Formatter("%(message)s")
        disk_formatter = logging.Formatter(
            "%(asctime)s %(levelname)s %(name)s %(message)s", "%Y-%m-%dT%H:%M:%S%z"
        )
        self.browser_handler.setFormatter(message_formatter)
        self.file_handler = RotatingFileHandler(
            log_path, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
        )
        self.file_handler.setFormatter(disk_formatter)
        self._restore_recent()
        self.logger.addHandler(self.file_handler)
        self.logger.addHandler(self.browser_handler)
        configure_terminal_logging()

    def persisted(self, *, tail_bytes: int | None = None) -> Iterator[str]:
        """Snapshot fixed log generations under the rotation lock, then stream unlocked."""
        handler = self.file_handler
        with ExitStack() as stack:
            parts = []
            handler.acquire()
            try:
                handler.flush()
                for index in range(handler.backupCount + 1):
                    path = handler.baseFilename + (f".{index}" if index else "")
                    try:
                        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                    except OSError:
                        continue
                    stream = stack.enter_context(os.fdopen(fd, "rb"))
                    info = os.fstat(fd)
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                        continue
                    size = info.st_size
                    start = 0 if tail_bytes is None else max(0, size - tail_bytes)
                    stream.seek(start)
                    parts.append((stream, size - start))
                    if tail_bytes is not None:
                        tail_bytes -= size - start
                        if not tail_bytes:
                            break
            finally:
                handler.release()
            for stream, remaining in reversed(parts):
                while remaining:
                    raw = stream.readline(remaining)
                    if not raw:
                        break
                    remaining -= len(raw)
                    yield browser_text(raw.decode("utf-8", errors="replace").rstrip("\n")) + "\n"

    def _restore_recent(self) -> None:
        # A reboot should leave recent exceptions visible. Bound startup I/O.
        current = None
        for line in self.persisted(tail_bytes=256 * 1024):
            match = _RECORD.match(line.rstrip("\n"))
            if match:
                if current:
                    self.browser_handler.append(current)
                timestamp, level, source, message = match.groups()
                current = dict(timestamp=timestamp[:-2] + ":" + timestamp[-2:], level=level,
                               source=source.removeprefix("cameraq."), message=message)
            elif current:
                current["message"] += "\n" + line.rstrip("\n")
        if current:
            self.browser_handler.append(current)

    def get_logger(self, source: str) -> logging.Logger:
        return self.logger.getChild(source)

    def recent(self, limit: int = 200) -> list[dict[str, Any]]:
        return self.browser_handler.recent(max(1, min(limit, 1000)))

    def clear_view(self) -> None:
        self.browser_handler.clear()

    def shutdown(self) -> None:
        for handler in list(self.logger.handlers):
            handler.flush()
            handler.close()
            self.logger.removeHandler(handler)
