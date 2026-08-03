from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from cameraq.config import ConfigService


class SuccessfulFFmpegProcess:
    """Small subprocess stand-in used by tests; no real encode is performed."""

    calls: list[tuple[list[str], Path]] = []

    def __init__(self, arguments: list[str], *, cwd: Path, **_kwargs: Any) -> None:
        self.arguments = arguments
        self.cwd = Path(cwd)
        self.returncode: int | None = None
        self.signals: list[int] = []
        self.terminated = False
        type(self).calls.append((list(arguments), self.cwd))

    def poll(self) -> int | None:
        return self.returncode

    def send_signal(self, selected: int) -> None:
        self.signals.append(selected)

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = -15

    def communicate(self) -> tuple[str, str]:
        if not self.terminated:
            output_path = self.cwd / self.arguments[-1]
            output_path.write_bytes(
                b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x08moovpreview"
            )
            self.returncode = 0
        return "", ""


@pytest.fixture
def config_data() -> dict:
    return {
        "schema_version": 1,
        "backend": "mock",
        "storage_path": "data/missions",
        "image": {"width": 640, "height": 480, "format": "jpeg", "jpeg_quality": 90},
        "orientation": {"rotation": 0, "horizontal_mirror": False, "vertical_mirror": False},
        "timelapse": {
            "interval_seconds": 0.1,
            "duration_seconds": 0.3,
            "exposure_time_seconds": 0,
            "output_frame_rate": 10,
        },
        "preview": {"width": 320, "height": 240, "fps": 5},
        "reliability": {
            "capture_timeout_margin_seconds": 0.05,
            "minimum_capture_timeout_seconds": 0.1,
            "exposure_timeout_multiplier": 5,
            "watchdog_grace_seconds": 0.05,
            "watchdog_poll_seconds": 0.01,
            "camera_restart_delay_seconds": 0.01,
            "camera_restart_timeout_seconds": 1,
            "worker_termination_grace_seconds": 0.05,
            "max_recovery_attempts": 3,
        },
        "low_storage_warning_threshold_bytes": 1024,
    }


@pytest.fixture
def config_service(tmp_path: Path, config_data: dict) -> ConfigService:
    path = tmp_path / "config" / "cameraq.json"
    path.parent.mkdir()
    path.write_text(json.dumps(config_data), encoding="utf-8")
    return ConfigService(path, tmp_path)


class RecordingLogger:
    def __init__(self) -> None:
        self.messages: list[tuple[str, tuple]] = []

    def __getattr__(self, level: str):
        def record(message: str, *args) -> None:
            self.messages.append((level, (message, *args)))

        return record


@pytest.fixture
def recording_logger() -> RecordingLogger:
    return RecordingLogger()
