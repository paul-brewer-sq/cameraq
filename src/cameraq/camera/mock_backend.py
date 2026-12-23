from __future__ import annotations

import io
import os
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from cameraq.config import AppConfig

from .base import FrameOutput
from .orientation import apply_pillow_orientation


class MockCameraBackend:
    def __init__(self) -> None:
        self._config: AppConfig | None = None
        self._preview_thread: threading.Thread | None = None
        self._preview_stop = threading.Event()
        self._frame_number = 0
        self._exposure_time_seconds = 0.0

    def initialize(self, config: AppConfig) -> None:
        self.configure(config)

    def configure(self, config: AppConfig) -> None:
        if self._preview_thread and self._preview_thread.is_alive():
            raise RuntimeError("Mock preview must be stopped before configuration.")
        self._config = config

    def info(self) -> dict[str, Any]:
        config = self._require_config()
        image_width = config.image.width
        image_height = config.image.height
        preview_width = config.preview.width
        preview_height = config.preview.height
        if config.orientation.rotation in (90, 270):
            image_width, image_height = image_height, image_width
            preview_width, preview_height = preview_height, preview_width
        return {
            "available": True,
            "backend": "mock",
            "model": "cameraQ Synthetic Camera",
            "mode": "synthetic",
            "configured_resolution": {
                "width": image_width,
                "height": image_height,
            },
            "preview_resolution": {
                "width": preview_width,
                "height": preview_height,
            },
            "capture_strategy": "shared_stream",
            "exposure_time_seconds": self._exposure_time_seconds,
        }

    def start_preview(self, output: FrameOutput) -> None:
        if self._preview_thread and self._preview_thread.is_alive():
            return
        self._preview_stop.clear()
        self._preview_thread = threading.Thread(
            target=self._preview_loop, args=(output,), name="cameraq-mock-preview", daemon=True
        )
        self._preview_thread.start()

    def _preview_loop(self, output: FrameOutput) -> None:
        config = self._require_config()
        interval = 1.0 / config.preview.fps
        while not self._preview_stop.is_set():
            self._frame_number += 1
            image = self._make_image(
                config.preview.width,
                config.preview.height,
                f"LIVE PREVIEW  /  FRAME {self._frame_number:06d}",
            )
            image = apply_pillow_orientation(image, config.orientation)
            buffer = io.BytesIO()
            image.save(buffer, format="JPEG", quality=78)
            output.write(buffer.getvalue())
            self._preview_stop.wait(interval)

    def stop_preview(self) -> None:
        self._preview_stop.set()
        if self._preview_thread and self._preview_thread is not threading.current_thread():
            self._preview_thread.join(timeout=2)
        self._preview_thread = None

    def capture_file(self, path: Path) -> None:
        config = self._require_config()
        self._frame_number += 1
        image = self._make_image(
            config.image.width,
            config.image.height,
            f"STILL CAPTURE  /  FRAME {self._frame_number:06d}",
        )
        image = apply_pillow_orientation(image, config.orientation)
        image.save(path, format="JPEG", quality=config.image.jpeg_quality)

    def set_exposure(self, exposure_time_seconds: float) -> None:
        self._exposure_time_seconds = float(exposure_time_seconds)

    def _make_image(self, width: int, height: int, label: str) -> Image.Image:
        image = Image.new("RGB", (width, height), "#101820")
        draw = ImageDraw.Draw(image)
        minor = max(24, min(width, height) // 12)
        major = minor * 4
        for x in range(0, width, minor):
            draw.line((x, 0, x, height), fill="#182b38" if x % major else "#27516a", width=1)
        for y in range(0, height, minor):
            draw.line((0, y, width, y), fill="#182b38" if y % major else "#27516a", width=1)
        draw.line((0, 0, width, height), fill="#2f8fbe", width=max(1, width // 500))
        draw.line((width, 0, 0, height), fill="#2f8fbe", width=max(1, width // 500))
        font = ImageFont.load_default(size=max(12, min(width, height) // 24))
        timestamp = datetime.now().astimezone().isoformat(timespec="seconds")
        lines = ["cameraQ / MOCK CAMERA", label, f"{width} x {height}", timestamp]
        y = max(16, height // 14)
        for line in lines:
            draw.text((max(16, width // 20), y), line, fill="#e8f1f5", font=font)
            y += max(22, min(width, height) // 18)
        return image

    def shutdown(self) -> None:
        self.stop_preview()

    def _require_config(self) -> AppConfig:
        if self._config is None:
            raise RuntimeError("Mock camera has not been initialized.")
        return self._config


class FaultInjectingMockCameraBackend(MockCameraBackend):
    """Deterministic process-safe fault source for reliability validation."""

    def __init__(
        self,
        *,
        capture_actions: list[str] | None = None,
        initialize_actions: list[str] | None = None,
        capture_counter: Any = None,
        initialize_counter: Any = None,
        capture_started_event: Any = None,
        capture_release_event: Any = None,
    ) -> None:
        super().__init__()
        self._capture_actions = list(capture_actions or [])
        self._initialize_actions = list(initialize_actions or [])
        self._capture_counter = capture_counter
        self._initialize_counter = initialize_counter
        self._capture_started_event = capture_started_event
        self._capture_release_event = capture_release_event

    @staticmethod
    def _next_action(actions: list[str], counter: Any) -> str:
        if counter is None:
            return actions.pop(0) if actions else "success"
        with counter.get_lock():
            index = counter.value
            counter.value += 1
        return actions[index] if index < len(actions) else "success"

    @staticmethod
    def _perform_fault(action: str, operation: str) -> None:
        if action == "success":
            return
        if action == "unsettled":
            from .exposure import ExposureControlError
            raise ExposureControlError("Injected exposure mismatch")
        if action == "exception":
            raise RuntimeError(f"Injected {operation} failure")
        if action == "hang":
            threading.Event().wait()
        raise RuntimeError(f"Unknown injected {operation} action: {action}")

    def initialize(self, config: AppConfig) -> None:
        action = self._next_action(
            self._initialize_actions,
            self._initialize_counter,
        )
        self._perform_fault(action, "initialization")
        super().initialize(config)

    def capture_file(self, path: Path) -> None:
        action = self._next_action(self._capture_actions, self._capture_counter)
        if self._capture_started_event is not None:
            self._capture_started_event.set()
        if action == "block":
            if self._capture_release_event is None:
                raise RuntimeError("Injected blocked capture has no release event")
            if not self._capture_release_event.wait(5):
                raise RuntimeError("Injected blocked capture was not released")
            action = "success"
        elif action == "exit":
            os._exit(73)
        self._perform_fault(action, "capture")
        super().capture_file(path)
