from __future__ import annotations

import logging
import threading
from collections import deque
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any


TERMINAL_LEVEL = logging.WARNING


def configure_terminal_logging() -> logging.Logger:
    """Configure quiet console logging before the full runtime is available."""
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    logging.getLogger("picamera2").setLevel(logging.WARNING)
    logger = logging.getLogger("cameraq")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if not any(getattr(handler, "cameraq_terminal", False) for handler in logger.handlers):
        handler = logging.StreamHandler()
        handler.cameraq_terminal = True
        handler.setLevel(TERMINAL_LEVEL)
        handler.setFormatter(
            logging.Formatter(
                "%(asctime)s %(levelname)s %(name)s %(message)s",
                "%Y-%m-%dT%H:%M:%S%z",
            )
        )
        logger.addHandler(handler)
    return logger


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
            "message": self.format(record),
        }
        with self._entries_lock:
            self._entries.append(entry)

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
        self.logger.addHandler(self.file_handler)
        self.logger.addHandler(self.browser_handler)
        configure_terminal_logging()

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
