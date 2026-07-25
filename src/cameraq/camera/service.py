from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from cameraq.config import AppConfig
from cameraq.errors import CameraQError, CameraUnavailableError, StateConflictError

from .base import CameraBackend
from .preview import PreviewOutput


class CameraService:
    def __init__(self, backend: CameraBackend, config: AppConfig, logger: Any) -> None:
        self._backend = backend
        self._config = config
        self._logger = logger
        self._state_lock = threading.RLock()
        self._operation_lock = threading.RLock()
        self._state = "unavailable"
        self._available = False
        self._preview_active = False
        self._timelapse_active = False
        self._initialization_error: str | None = None
        self.preview_output = PreviewOutput()

    def initialize(self) -> None:
        try:
            self._backend.initialize(self._config)
            with self._state_lock:
                self._available = True
                self._state = "idle"
                self._initialization_error = None
            self._logger.info("Camera initialized: %s", self._backend.info().get("model"))
        except Exception as exc:
            with self._state_lock:
                self._available = False
                self._state = "unavailable"
                self._initialization_error = str(exc)
            self._logger.exception("Camera initialization failed: %s", exc)

    @property
    def state(self) -> str:
        with self._state_lock:
            return self._state

    @property
    def preview_active(self) -> bool:
        with self._state_lock:
            return self._preview_active

    @property
    def timelapse_active(self) -> bool:
        with self._state_lock:
            return self._timelapse_active

    def status(self) -> dict[str, Any]:
        with self._state_lock:
            details = self._backend.info() if self._available else {
                "available": False,
                "backend": self._config.backend,
                "model": None,
                "mode": None,
                "configured_resolution": {
                    "width": self._config.image.width,
                    "height": self._config.image.height,
                },
                "preview_resolution": {
                    "width": self._config.preview.width,
                    "height": self._config.preview.height,
                },
                "capture_strategy": None,
            }
            details.update(
                {
                    "state": self._state,
                    "preview_active": self._preview_active,
                    "timelapse_active": self._timelapse_active,
                    "initialization_error": self._initialization_error,
                    "settings": {
                        "image": self._config.image.__dict__,
                        "orientation": self._config.orientation.__dict__,
                    },
                }
            )
            return details

    def _require_available(self) -> None:
        if not self._available:
            detail = f" Camera initialization failed: {self._initialization_error}" if self._initialization_error else ""
            raise CameraUnavailableError(f"No supported camera is available.{detail}")

    def start_preview(self) -> dict[str, Any]:
        with self._operation_lock:
            self._require_available()
            if self.preview_active:
                return self.status()
            try:
                self.preview_output.clear()
                self._backend.start_preview(self.preview_output)
                with self._state_lock:
                    self._preview_active = True
                    self._state = "timelapse_running" if self._timelapse_active else "previewing"
                self._logger.info("Preview started.")
            except Exception as exc:
                with self._state_lock:
                    self._state = "error"
                self._logger.exception("Preview start failed: %s", exc)
                raise CameraQError("preview_failed", f"Preview failed to start: {exc}", 500) from exc
            return self.status()

    def stop_preview(self) -> dict[str, Any]:
        with self._operation_lock:
            if not self.preview_active:
                return self.status()
            try:
                self._backend.stop_preview()
            except Exception as exc:
                with self._state_lock:
                    self._state = "error"
                self._logger.exception("Preview stop failed: %s", exc)
                raise CameraQError("preview_stop_failed", f"Preview failed to stop: {exc}", 500) from exc
            with self._state_lock:
                self._preview_active = False
                self._state = "timelapse_running" if self._timelapse_active else "idle"
            self.preview_output.clear()
            self._logger.info("Preview stopped.")
            return self.status()

    def apply_config(self, config: AppConfig) -> None:
        with self._operation_lock:
            if self.timelapse_active:
                raise StateConflictError(
                    "camera_busy", "Camera settings cannot be changed while a time-lapse is active."
                )
            was_previewing = self.preview_active
            if not self._available:
                self._config = config
                return
            try:
                if was_previewing:
                    self._backend.stop_preview()
                    with self._state_lock:
                        self._preview_active = False
                    self.preview_output.clear()
                self._backend.configure(config)
                self._config = config
                if was_previewing:
                    self._backend.start_preview(self.preview_output)
                    with self._state_lock:
                        self._preview_active = True
                with self._state_lock:
                    self._state = "previewing" if self._preview_active else "idle"
                self._logger.info("Camera configuration applied.")
            except Exception as exc:
                with self._state_lock:
                    self._state = "error"
                    self._preview_active = False
                self._logger.exception("Camera configuration failed: %s", exc)
                raise CameraQError(
                    "camera_configuration_failed", f"Camera configuration failed: {exc}", 500
                ) from exc

    def capture_file(
        self,
        path: Path,
        *,
        timelapse: bool = False,
        exposure_time_seconds: float = 0.0,
    ) -> None:
        with self._operation_lock:
            self._require_available()
            if self.timelapse_active and not timelapse:
                raise StateConflictError(
                    "timelapse_running", "A still cannot be captured while a time-lapse is active."
                )
            with self._state_lock:
                if not timelapse:
                    self._state = "capturing_still"
            manual_still_exposure = not timelapse and exposure_time_seconds > 0
            capture_error: Exception | None = None
            exposure_restore_error: Exception | None = None
            try:
                if manual_still_exposure:
                    self._apply_exposure(exposure_time_seconds)
                    self._logger.info(
                        "Manual still exposure applied: %.3f seconds.",
                        exposure_time_seconds,
                    )
                self._backend.capture_file(path)
            except Exception as exc:
                capture_error = exc
                self._logger.exception("Image capture failed: %s", exc)
            finally:
                if manual_still_exposure:
                    exposure_restore_error = self._restore_auto_exposure(
                        "Automatic exposure could not be restored after still capture: %s"
                    )

            if capture_error is not None:
                with self._state_lock:
                    self._state = "error"
                raise CameraQError(
                    "capture_failed",
                    f"Image capture failed: {capture_error}",
                    500,
                ) from capture_error
            if exposure_restore_error is not None:
                with self._state_lock:
                    self._state = "error"
                raise CameraQError(
                    "exposure_restore_failed",
                    "The image was captured, but automatic exposure could not be restored: "
                    f"{exposure_restore_error}",
                    500,
                ) from exposure_restore_error
            with self._state_lock:
                self._state = (
                    "timelapse_running"
                    if self._timelapse_active
                    else "previewing"
                    if self._preview_active
                    else "idle"
                )

    def begin_timelapse(self, exposure_time_seconds: float = 0.0) -> None:
        with self._operation_lock:
            self._require_available()
            if self.timelapse_active:
                raise StateConflictError("timelapse_already_running", "A time-lapse job is already active.")
            self._apply_exposure(exposure_time_seconds)
            with self._state_lock:
                self._timelapse_active = True
                self._state = "timelapse_running"

    def end_timelapse(self, *, failed: bool = False) -> None:
        with self._operation_lock:
            exposure_restore_error = self._restore_auto_exposure(
                "Automatic exposure could not be restored: %s"
            )
            exposure_reset_failed = exposure_restore_error is not None
            with self._state_lock:
                self._timelapse_active = False
                self._state = (
                    "error"
                    if failed or exposure_reset_failed
                    else "previewing"
                    if self._preview_active
                    else "idle"
                )

    def _apply_exposure(self, exposure_time_seconds: float) -> None:
        self._backend.set_exposure(exposure_time_seconds)

    def _restore_auto_exposure(self, failure_message: str) -> Exception | None:
        try:
            self._apply_exposure(0.0)
        except Exception as exc:
            self._logger.exception(failure_message, exc)
            return exc
        return None

    def shutdown(self) -> None:
        with self._operation_lock:
            try:
                self._backend.shutdown()
            except Exception as exc:
                self._logger.exception("Camera shutdown failed: %s", exc)
            finally:
                with self._state_lock:
                    self._available = False
                    self._preview_active = False
                    self._timelapse_active = False
                    self._state = "unavailable"
                self.preview_output.clear()
                self._logger.info("Camera released.")
