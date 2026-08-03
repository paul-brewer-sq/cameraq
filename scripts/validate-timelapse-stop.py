#!/usr/bin/env python3
"""Real-wall-clock integration check for authoritative timelapse stop time."""

from __future__ import annotations

import argparse
import json
import logging
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from cameraq.camera.mock_backend import MockCameraBackend
from cameraq.camera.service import CameraService
from cameraq.capture import CaptureService
from cameraq.config import ConfigService
from cameraq.storage import StorageService


class SlowMockCameraBackend(MockCameraBackend):
    def __init__(self, delays: list[float]) -> None:
        super().__init__()
        self._delays = list(delays)
        self.capture_started_at: list[str] = []
        self.capture_started_monotonic: list[float] = []

    def capture_file(self, path: Path) -> None:
        self.capture_started_at.append(
            datetime.now().astimezone().isoformat(timespec="microseconds")
        )
        self.capture_started_monotonic.append(time.monotonic())
        delay = self._delays.pop(0) if self._delays else 0.0
        if delay:
            time.sleep(delay)
        super().capture_file(path)


class SuccessfulPreviewProcess:
    def __init__(self, arguments: list[str], *, cwd: Path, **_kwargs: Any) -> None:
        self.arguments = arguments
        self.cwd = Path(cwd)
        self.returncode: int | None = None

    def poll(self) -> int | None:
        return self.returncode

    def send_signal(self, _signal: int) -> None:
        return None

    def terminate(self) -> None:
        self.returncode = -15

    def communicate(self) -> tuple[str, str]:
        output = self.cwd / self.arguments[-1]
        output.write_bytes(
            b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x08moovintegration"
        )
        self.returncode = 0
        return "", ""


def configuration(storage_path: str) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "backend": "mock",
        "storage_path": storage_path,
        "image": {
            "width": 640,
            "height": 480,
            "format": "jpeg",
            "jpeg_quality": 90,
        },
        "orientation": {
            "rotation": 0,
            "horizontal_mirror": False,
            "vertical_mirror": False,
        },
        "timelapse": {
            "interval_seconds": 60,
            "duration_seconds": 600,
            "exposure_time_seconds": 0,
            "output_frame_rate": 10,
        },
        "preview": {"width": 320, "height": 240, "fps": 5},
        "reliability": {
            "capture_timeout_margin_seconds": 1,
            "minimum_capture_timeout_seconds": 180,
            "exposure_timeout_multiplier": 5,
            "watchdog_grace_seconds": 10,
            "watchdog_poll_seconds": 0.25,
            "camera_restart_delay_seconds": 0.1,
            "camera_restart_timeout_seconds": 20,
            "worker_termination_grace_seconds": 1,
            "max_recovery_attempts": 3,
        },
        "low_storage_warning_threshold_bytes": 0,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--duration", type=float, default=600.0)
    parser.add_argument("--interval", type=float, default=60.0)
    parser.add_argument(
        "--capture-delays",
        default="61,61,61,61,121",
        help="Comma-separated real capture delays in seconds.",
    )
    parser.add_argument("--timeout-margin", type=float, default=30.0)
    args = parser.parse_args()
    delays = [
        float(value)
        for value in args.capture_delays.split(",")
        if value.strip()
    ]

    with tempfile.TemporaryDirectory(prefix="cameraq-stop-validation-") as selected:
        root = Path(selected)
        config_path = root / "cameraq.json"
        config_data = configuration("missions")
        config_data["timelapse"]["duration_seconds"] = args.duration
        config_data["timelapse"]["interval_seconds"] = args.interval
        config_path.write_text(json.dumps(config_data), encoding="utf-8")
        config = ConfigService(config_path, root)
        logger = logging.getLogger("cameraq-stop-validation")
        logger.addHandler(logging.StreamHandler())
        logger.setLevel(logging.INFO)
        backend = SlowMockCameraBackend(delays)
        camera = CameraService(backend, config.get(), logger)
        camera.initialize()
        storage = StorageService(config, logger)
        capture = CaptureService(
            camera,
            storage,
            config,
            logger,
            ffmpeg_locator=lambda _name: "/usr/bin/ffmpeg",
            preview_process_factory=SuccessfulPreviewProcess,
        )
        enqueue_calls: list[str] = []
        original_enqueue = capture._preview_video.enqueue

        def record_enqueue(mission_id: str, **kwargs: Any) -> None:
            enqueue_calls.append(mission_id)
            original_enqueue(mission_id, **kwargs)

        capture._preview_video.enqueue = record_enqueue
        started_monotonic = time.monotonic()
        started = capture.start_timelapse(
            mission_name="real-ten-minute-stop-validation",
            interval_seconds=args.interval,
            duration_seconds=args.duration,
            exposure_time_seconds=0,
        )
        timeout_at = started_monotonic + args.duration + args.timeout_margin
        terminal = capture.status()
        while (
            terminal["state"]
            in {
                "running",
                "recovering_camera",
                "stopping",
                "generating_preview",
            }
            and time.monotonic() < timeout_at
        ):
            time.sleep(0.25)
            terminal = capture.status()
        metadata = storage.mission(started["mission_id"])
        actual_start = datetime.fromisoformat(metadata["actual_start_at"])
        stop_at = datetime.fromisoformat(metadata["stop_at"])
        completed_at = datetime.fromisoformat(metadata["actual_completed_at"])
        frame_offsets = [
            round(value - started_monotonic, 3)
            for value in backend.capture_started_monotonic
        ]
        result = {
            "state": terminal["state"],
            "mission_id": started["mission_id"],
            "requested_duration_seconds": metadata[
                "requested_duration_seconds"
            ],
            "actual_start_at": metadata["actual_start_at"],
            "stop_at": metadata["stop_at"],
            "actual_completed_at": metadata["actual_completed_at"],
            "actual_duration_seconds": metadata["actual_duration_seconds"],
            "estimated_frames": metadata["estimated_frames"],
            "captured_frames": metadata["captured_frames"],
            "skipped_capture_slots": metadata["skipped_capture_slots"],
            "completion_reason": metadata["completion_reason"],
            "preview_enqueue_count": len(enqueue_calls),
            "frame_start_offsets_seconds": frame_offsets,
            "last_frame_started_before_stop": (
                not backend.capture_started_at
                or datetime.fromisoformat(backend.capture_started_at[-1]) < stop_at
            ),
        }
        print(json.dumps(result, indent=2))
        errors = []
        if terminal["state"] != "completed":
            errors.append(f"terminal state was {terminal['state']}")
        if any(
            datetime.fromisoformat(value) >= stop_at
            for value in backend.capture_started_at
        ):
            errors.append("a frame began at or after stop_at")
        if metadata["captured_frames"] == metadata["estimated_frames"]:
            errors.append("actual frame count did not demonstrate estimate divergence")
        if completed_at < stop_at:
            errors.append("capture phase completed before stop_at")
        if (stop_at - actual_start).total_seconds() != args.duration:
            errors.append("stop_at did not preserve the requested duration")
        if len(enqueue_calls) != 1:
            errors.append("preview generation was not queued exactly once")
        if metadata["completion_reason"] != "scheduled_duration_reached":
            errors.append("unexpected completion reason")
        capture.shutdown()
        camera.shutdown()
        if errors:
            print(json.dumps({"errors": errors}, indent=2))
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
