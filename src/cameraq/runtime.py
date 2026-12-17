from __future__ import annotations

import threading
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from cameraq.camera.isolated_backend import IsolatedCameraBackend
from cameraq.camera.mock_backend import MockCameraBackend
from cameraq.camera.service import CameraService
from cameraq.capture import CaptureService
from cameraq.config import AppConfig, ConfigService
from cameraq.errors import StateConflictError
from cameraq.logging_service import LoggingService
from cameraq.storage import StorageService
from cameraq.system import SystemService


@dataclass
class RuntimeServices:
    config: ConfigService
    logging: LoggingService
    storage: StorageService
    camera: CameraService
    capture: CaptureService
    system: SystemService

    def __post_init__(self) -> None:
        self._shutdown_lock = threading.Lock()
        self._shutdown_complete = False

    def update_camera_config(self, candidate: AppConfig) -> None:
        if self.capture.status()["state"] in self.capture.ACTIVE_STATES:
            raise StateConflictError("camera_busy", "Image settings are locked for this mission.")
        previous = self.config.get()
        was_previewing = self.camera.preview_active
        try:
            self.camera.apply_config(candidate)
        except Exception:
            try:
                self.camera.apply_config(previous)
                if was_previewing and not self.camera.preview_active:
                    self.camera.start_preview()
            except Exception:
                self.logging.get_logger("runtime").exception(
                    "Camera configuration rollback failed after a hardware error."
                )
            raise
        try:
            self.config.replace(candidate)
        except Exception:
            try:
                self.camera.apply_config(previous)
            except Exception:
                self.logging.get_logger("runtime").exception(
                    "Camera configuration rollback failed after persistence error."
                )
            raise
        active = self.storage.active()
        if active is not None and active["status"] in self.storage.CAPTURE_STATUSES:
            try:
                self.storage.update_active(
                    image_settings=asdict(candidate.image),
                    orientation=asdict(candidate.orientation),
                )
            except Exception:
                self.logging.get_logger("runtime").exception(
                    "Active mission metadata did not record updated camera settings."
                )

    def update_non_camera_config(self, candidate: AppConfig) -> None:
        self.config.replace(candidate)
        active = self.storage.active()
        if active and active.get("mission_type") == "manual" and active["status"] in self.storage.CAPTURE_STATUSES:
            try:
                self.storage.update_active(capture_settings=candidate.timelapse.to_dict())
            except Exception:
                self.logging.get_logger("runtime").exception(
                    "Active mission metadata did not record updated time-lapse settings."
                )

    def shutdown(self) -> None:
        with self._shutdown_lock:
            if self._shutdown_complete:
                return
            self._shutdown_complete = True
        logger = self.logging.get_logger("application")
        logger.info("Application shutdown requested.")
        failures = []
        for service_name, shutdown in (
            ("capture service", self.capture.shutdown),
            ("camera service", self.camera.shutdown),
        ):
            try:
                shutdown()
            except Exception as exc:
                failures.append(service_name)
                logger.exception("Application shutdown failure in %s: %s", service_name, exc)
        if failures:
            logger.error("Application shutdown failed: %s.", ", ".join(failures))
        else:
            logger.info("Application shutdown complete.")
        self.logging.shutdown()


def build_runtime(
    project_root: Path,
    config_path: Path,
    *,
    backend_override: str | None = None,
) -> RuntimeServices:
    config = ConfigService(config_path, project_root)
    logging_service = LoggingService(project_root / "logs" / "cameraq.log")
    app_logger = logging_service.get_logger("application")
    app_logger.info("cameraQ application starting.")

    storage = StorageService(config, logging_service.get_logger("storage"))
    selected_backend = backend_override or config.get().backend
    backend: Any
    if selected_backend == "mock":
        backend = MockCameraBackend()
    else:
        backend = IsolatedCameraBackend()
    camera = CameraService(backend, config.get(), logging_service.get_logger("camera_service"))
    camera.initialize()
    capture = CaptureService(camera, storage, config, logging_service.get_logger("capture_service"))
    system = SystemService(
        storage, lambda: camera.state, logging_service.get_logger("system")
    )
    app_logger.info("cameraQ application ready using %s backend.", selected_backend)
    return RuntimeServices(config, logging_service, storage, camera, capture, system)
