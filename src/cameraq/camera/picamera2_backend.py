from __future__ import annotations

import io
import os
import time
from pathlib import Path
from typing import Any

from PIL import Image

from cameraq.config import AppConfig

from .base import FrameOutput
from .orientation import apply_pillow_orientation, transform_flags


class OrientedPreviewOutput(io.BufferedIOBase):
    def __init__(self, output: FrameOutput, config: AppConfig) -> None:
        super().__init__()
        self._output = output
        self._orientation = config.orientation

    def writable(self) -> bool:
        return True

    def write(self, frame: bytes) -> int:
        with Image.open(io.BytesIO(frame)) as source:
            image = apply_pillow_orientation(source, self._orientation)
            buffer = io.BytesIO()
            image.save(buffer, format="JPEG", quality=82)
        self._output.write(buffer.getvalue())
        return len(frame)

    def flush(self) -> None:
        self._output.flush()


class Picamera2Backend:
    def __init__(self) -> None:
        self._camera: Any = None
        self._encoder: Any = None
        self._started = False
        self._preview_active = False
        self._preview_output: Any = None
        self._software_orientation = False
        self._config: AppConfig | None = None
        self._info: dict[str, Any] = {}

    def initialize(self, config: AppConfig) -> None:
        os.environ.setdefault("LIBCAMERA_LOG_LEVELS", "*:ERROR")
        from picamera2 import Picamera2

        self._camera = Picamera2()
        self.configure(config)

    def configure(self, config: AppConfig) -> None:
        if self._camera is None:
            raise RuntimeError("Picamera2 has not been initialized.")
        if self._preview_active:
            raise RuntimeError("Preview must be stopped before camera configuration.")
        self._stop_camera()

        from libcamera import Transform

        horizontal, vertical, transpose = transform_flags(config.orientation)
        self._software_orientation = transpose
        transform = (
            Transform()
            if self._software_orientation
            else Transform(hflip=horizontal, vflip=vertical, transpose=False)
        )
        frame_duration = int(1_000_000 / config.preview.fps)
        main_size = (config.image.width, config.image.height)
        preview_size = (config.preview.width, config.preview.height)
        main_format = "RGB888" if self._software_orientation else "YUV420"
        camera_config = self._camera.create_video_configuration(
            main={"size": main_size, "format": main_format},
            lores={"size": preview_size, "format": "YUV420"},
            transform=transform,
            buffer_count=4,
            controls={"FrameDurationLimits": (frame_duration, frame_duration)},
            display=None,
            encode="lores",
        )
        self._camera.configure(camera_config)
        self._camera.options["quality"] = config.image.jpeg_quality
        self._config = config

        properties = self._camera.camera_properties
        configured_main = camera_config["main"]["size"]
        configured_lores = camera_config["lores"]["size"]
        if self._software_orientation:
            configured_main = (configured_main[1], configured_main[0])
            configured_lores = (configured_lores[1], configured_lores[0])
        raw = camera_config.get("raw") or {}
        self._info = {
            "available": True,
            "backend": "picamera2",
            "model": properties.get("Model", "Raspberry Pi Camera"),
            "mode": f"{raw.get('size', 'auto')} {raw.get('format', '')}".strip(),
            "configured_resolution": {"width": configured_main[0], "height": configured_main[1]},
            "preview_resolution": {"width": configured_lores[0], "height": configured_lores[1]},
            "capture_strategy": "dual_stream_software_orientation"
            if self._software_orientation
            else "dual_stream",
        }

    def info(self) -> dict[str, Any]:
        return dict(self._info)

    def start_preview(self, output: FrameOutput) -> None:
        if self._camera is None:
            raise RuntimeError("Picamera2 has not been initialized.")
        if self._preview_active:
            return
        from picamera2.encoders import MJPEGEncoder
        from picamera2.outputs import FileOutput

        self._encoder = MJPEGEncoder()
        self._preview_output = (
            OrientedPreviewOutput(output, self._config) if self._software_orientation else output
        )
        self._camera.start_encoder(self._encoder, FileOutput(self._preview_output), name="lores")
        try:
            if not self._started:
                self._camera.start()
                self._started = True
            self._preview_active = True
        except Exception:
            self._camera.stop_encoder(self._encoder)
            self._encoder = None
            raise

    def stop_preview(self) -> None:
        if self._camera is None or not self._preview_active:
            return
        self._camera.stop_encoder(self._encoder)
        self._encoder = None
        self._preview_output = None
        self._preview_active = False
        self._stop_camera()

    def capture_file(self, path: Path) -> None:
        if self._camera is None:
            raise RuntimeError("Picamera2 has not been initialized.")
        started_for_capture = not self._started
        if started_for_capture:
            self._camera.start()
            self._started = True
            time.sleep(0.75)
        try:
            if self._software_orientation:
                image = self._camera.capture_image(name="main")
                image = apply_pillow_orientation(image, self._config.orientation)
                image.save(path, format="JPEG", quality=self._config.image.jpeg_quality)
            else:
                self._camera.capture_file(str(path), name="main", format="jpeg")
        finally:
            if started_for_capture:
                self._stop_camera()

    def set_exposure(self, exposure_time_seconds: float) -> None:
        if self._camera is None or self._config is None:
            raise RuntimeError("Picamera2 has not been initialized.")
        if exposure_time_seconds > 0:
            exposure_microseconds = max(1, round(exposure_time_seconds * 1_000_000))
            self._camera.set_controls(
                {
                    "AeEnable": False,
                    "ExposureTime": exposure_microseconds,
                    "FrameDurationLimits": (exposure_microseconds, exposure_microseconds),
                }
            )
        else:
            frame_duration = int(1_000_000 / self._config.preview.fps)
            self._camera.set_controls(
                {
                    "AeEnable": True,
                    "FrameDurationLimits": (frame_duration, frame_duration),
                }
            )

    def _stop_camera(self) -> None:
        if self._camera is not None and self._started:
            self._camera.stop()
            self._started = False

    def shutdown(self) -> None:
        if self._camera is None:
            return
        try:
            self.stop_preview()
            self._stop_camera()
        finally:
            self._camera.close()
            self._camera = None
