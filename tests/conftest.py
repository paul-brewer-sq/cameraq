from __future__ import annotations

import json
from pathlib import Path

import pytest

from cameraq.config import ConfigService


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
