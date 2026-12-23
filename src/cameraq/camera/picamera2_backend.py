from __future__ import annotations

import contextlib
import io
import logging
import os
import time
from pathlib import Path
from typing import Any

from PIL import Image

from cameraq.config import AppConfig

from .base import FrameOutput
from .exposure import (
    MIN_FRAME_US, SHORT_LIMIT_US, ExposureControlError, ImageStorageError, matches_exposure, valid_exposure,
)
from .orientation import apply_pillow_orientation, transform_flags


LOGGER = logging.getLogger(__name__)
PIPELINE_RECOVERY_DELAY_SECONDS = 1.0
EXPOSURE_SETTLE_MINIMUM_SECONDS = 3.0
EXPOSURE_SETTLE_FRAME_MULTIPLIER = 4.0
EXPOSURE_TOLERANCE_RATIO = 0.02
EXPOSURE_TOLERANCE_MINIMUM_MICROSECONDS = 1_000
# The live sweep through 100 ms took up to ten returns to reflect a change.
# This includes the transition out of the minimum frame duration, where a
# queued shutter can already be inside the new integration margin. A cold
# start applies controls before streaming and has no preview backlog.
LIVE_SWEEP_MAX_US = 100_000
LIVE_BACKLOG = 9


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
        self.capture_progress: Any = None
        self._camera: Any = None
        self._encoder: Any = None
        self._started = False
        self._preview_active = False
        self._preview_output: Any = None
        self._software_orientation = False
        self._config: AppConfig | None = None
        self._info: dict[str, Any] = {}
        self._full_imx477 = False
        self._last_timestamp = None
        self._live_change = False
        self._exposure_time_seconds = 0.0

    def initialize(self, config: AppConfig) -> None:
        os.environ.setdefault("LIBCAMERA_LOG_LEVELS", "*:ERROR")
        self._camera = self._new_camera()
        self.configure(config)

    def _new_camera(self) -> Any:
        from picamera2 import Picamera2

        return Picamera2()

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
        exposure_control = getattr(self._camera, "camera_controls", {}).get("ExposureTime")
        exposure_limits = (
            (max(1, exposure_control[0]) / 1e6, exposure_control[1] / 1e6)
            if exposure_control else None
        )
        durations = getattr(self._camera, "camera_controls", {}).get("FrameDurationLimits")
        self._full_imx477 = bool(
            properties.get("Model") == "imx477" and raw.get("size") == (4056, 3040)
            and exposure_control and exposure_control[0] == 110
            and durations and durations[0] == MIN_FRAME_US
        )
        self._last_timestamp = None
        self._live_change = False
        self._info = {
            "available": True,
            "backend": "picamera2",
            "exposure_limits_seconds": exposure_limits,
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
        try:
            self._start_preview_once(output)
        except Exception as exc:
            if not self._is_pipeline_broken_pipe(exc):
                raise
            LOGGER.warning(
                "Camera pipeline returned EPIPE while starting preview; "
                "recreating Picamera2 and retrying once."
            )
            self._recreate_camera()
            self._start_preview_once(output)

    def _start_preview_once(self, output: FrameOutput) -> None:
        from picamera2.encoders import MJPEGEncoder
        from picamera2.outputs import FileOutput

        self._encoder = MJPEGEncoder()
        self._preview_output = (
            OrientedPreviewOutput(output, self._config) if self._software_orientation else output
        )
        try:
            self._camera.start_encoder(
                self._encoder, FileOutput(self._preview_output), name="lores"
            )
            if not self._started:
                self._camera.start()
                self._started = True
            self._preview_active = True
        except Exception:
            with contextlib.suppress(Exception):
                self._camera.stop_encoder(self._encoder)
            self._encoder = None
            self._preview_output = None
            self._preview_active = False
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
        self._capture_with_recovery(path, metered=False)

    def capture_timelapse_file(self, path: Path, *, ceiling: float | None = None) -> dict[str, Any] | None:
        return self._capture_with_recovery(path, metered=True, ceiling=ceiling)

    def _capture_with_recovery(self, path: Path, *, metered: bool, ceiling: float | None = None) -> dict[str, Any] | None:
        if self._camera is None:
            raise RuntimeError("Picamera2 has not been initialized.")
        try:
            return self._capture_file_once(path, metered=metered, ceiling=ceiling)
        except Exception as exc:
            if not self._is_pipeline_broken_pipe(exc):
                raise
            LOGGER.warning(
                "Camera pipeline returned EPIPE while starting image capture; "
                "recreating Picamera2 and retrying once."
            )
            self._recreate_camera()
            return self._capture_file_once(path, metered=metered, ceiling=ceiling)

    def _stage(self, message: str) -> None:
        if self.capture_progress is not None:
            self.capture_progress.value = message.encode("ascii", errors="replace")[:159]

    def _capture_file_once(self, path: Path, *, metered: bool, ceiling: float | None = None) -> dict[str, Any] | None:
        started_for_capture = not self._started
        if started_for_capture:
            self._stage("starting camera")
            self._camera.start()
            self._started = True
            time.sleep(0.75)
        try:
            if metered:
                return self._capture_metered_request(path, ceiling)
            if self._exposure_time_seconds > 0:
                self._wait_for_manual_exposure()
            if self._software_orientation:
                image = self._camera.capture_image(name="main")
                image = apply_pillow_orientation(image, self._config.orientation)
                image.save(path, format="JPEG", quality=self._config.image.jpeg_quality)
            else:
                self._camera.capture_file(str(path), name="main", format="jpeg")
        finally:
            if started_for_capture:
                self._stage("stopping camera")
                self._stop_camera()
            self._stage("returning result")

    def _capture_metered_request(self, path: Path, ceiling: float | None) -> dict[str, Any] | None:
        target = round(self._exposure_time_seconds * 1e6)
        backlog = LIVE_BACKLOG if (
            self._full_imx477 and self._live_change and 0 < target <= LIVE_SWEEP_MAX_US
        ) else 0
        self._live_change = False
        began = time.monotonic()
        valid_requests = 0
        deadline = time.monotonic() + max(
            EXPOSURE_SETTLE_MINIMUM_SECONDS,
            self._exposure_time_seconds * EXPOSURE_SETTLE_FRAME_MULTIPLIER,
        )
        discarded = 0
        observed = None
        maximum_us = int(ceiling * 1e6) if ceiling is not None else None
        while time.monotonic() < deadline:
            self._stage(f"awaiting request target_us={target} last_us={observed} discarded={discarded}")
            request = self._camera.capture_request()
            try:
                self._stage("reading exposure metadata")
                metadata = request.get_metadata()
                observed = metadata.get("ExposureTime")
                timestamp = metadata.get("SensorTimestamp")
                if not valid_exposure(observed) or (timestamp is not None and (
                    not valid_exposure(timestamp) or
                    (self._last_timestamp is not None and timestamp <= self._last_timestamp)
                )):
                    discarded += 1
                    continue
                if timestamp is not None:
                    self._last_timestamp = timestamp
                valid_requests += 1
                if maximum_us is not None and observed > maximum_us:
                    # Even the initial AE frame must respect a short operator target.
                    if not target:
                        target = maximum_us
                        self._apply_exposure_controls(ceiling)
                        if self._full_imx477 and target <= LIVE_SWEEP_MAX_US:
                            backlog = discarded + 1 + LIVE_BACKLOG
                    discarded += 1
                    continue
                if discarded < backlog or not matches_exposure(target, observed, self._full_imx477):
                    discarded += 1
                    continue
                verified_after = time.monotonic() - began
                self._stage(f"saving JPEG actual_us={observed} discarded={discarded}")
                try:
                    if self._software_orientation:
                        image = apply_pillow_orientation(
                            request.make_image("main"), self._config.orientation
                        )
                        image.save(path, format="JPEG", quality=self._config.image.jpeg_quality)
                    else:
                        request.save("main", str(path), format="jpeg")
                except OSError as exc:
                    raise ImageStorageError(str(exc)) from exc
                return {
                    "actual_exposure_seconds": observed / 1e6 if observed else None,
                    "analogue_gain": metadata.get("AnalogueGain"),
                    "digital_gain": metadata.get("DigitalGain"),
                    "settling_frames_discarded": discarded,
                    "submitted_exposure_us": target or None,
                    "exposure_verification": (
                        "native" if not target else "exact" if target == observed
                        else "sensor_quantized" if self._full_imx477 and target <= SHORT_LIMIT_US
                        else "within_tolerance"
                    ),
                    "frame_duration_us": metadata.get("FrameDuration"),
                    "sensor_timestamp_ns": timestamp,
                    "settling_seconds": round(verified_after, 6),
                }
            finally:
                self._stage(f"releasing request actual_us={observed} discarded={discarded}")
                request.release()
        error = ExposureControlError if valid_requests else RuntimeError
        raise error(
            f"Camera did not settle at requested exposure {target} us. "
            f"Last observed {observed} us, discarded {discarded} requests."
        )

    def set_exposure(self, exposure_time_seconds: float) -> None:
        if self._camera is None or self._config is None:
            raise RuntimeError("Picamera2 has not been initialized.")
        if self._started and exposure_time_seconds != self._exposure_time_seconds:
            self._live_change = True
        self._apply_exposure_controls(exposure_time_seconds)
        self._exposure_time_seconds = float(exposure_time_seconds)

    def _apply_exposure_controls(self, exposure_time_seconds: float) -> None:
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

    def _wait_for_manual_exposure(self) -> None:
        """Discard queued frames until sensor metadata reflects the requested exposure."""
        target_microseconds = round(self._exposure_time_seconds * 1_000_000)
        tolerance = max(
            EXPOSURE_TOLERANCE_MINIMUM_MICROSECONDS,
            round(target_microseconds * EXPOSURE_TOLERANCE_RATIO),
        )
        timeout_seconds = max(
            EXPOSURE_SETTLE_MINIMUM_SECONDS,
            self._exposure_time_seconds * EXPOSURE_SETTLE_FRAME_MULTIPLIER,
        )
        deadline = time.monotonic() + timeout_seconds
        observed: Any = None

        while time.monotonic() < deadline:
            metadata = self._camera.capture_metadata()
            observed = metadata.get("ExposureTime")
            if isinstance(observed, (int, float)) and abs(observed - target_microseconds) <= tolerance:
                return

        raise RuntimeError(
            "Camera did not apply the requested manual exposure before capture "
            f"(requested {target_microseconds} us, last observed {observed!r} us)."
        )

    @staticmethod
    def _is_pipeline_broken_pipe(exc: Exception) -> bool:
        return isinstance(exc, RuntimeError) and "broken pipe" in str(exc).casefold()

    def _recreate_camera(self) -> None:
        if self._config is None:
            raise RuntimeError("Picamera2 has not been configured.")

        config = self._config
        exposure_time_seconds = self._exposure_time_seconds
        previous_camera = self._camera
        self._camera = None
        self._started = False
        self._preview_active = False
        self._encoder = None
        self._preview_output = None
        if previous_camera is not None:
            with contextlib.suppress(Exception):
                previous_camera.close()

        time.sleep(PIPELINE_RECOVERY_DELAY_SECONDS)
        self._camera = self._new_camera()
        try:
            self.configure(config)
            if exposure_time_seconds > 0:
                self._apply_exposure_controls(exposure_time_seconds)
        except Exception:
            with contextlib.suppress(Exception):
                self._camera.close()
            self._camera = None
            raise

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
            self._exposure_time_seconds = 0.0
