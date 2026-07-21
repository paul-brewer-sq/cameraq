from __future__ import annotations

from cameraq.app import create_app
from cameraq.camera.service import CameraService
from cameraq.capture import CaptureService
from cameraq.errors import CameraUnavailableError
from cameraq.logging_service import LoggingService
from cameraq.runtime import RuntimeServices
from cameraq.storage import StorageService
from cameraq.system import SystemService


class FailingBackend:
    def initialize(self, _config) -> None:
        raise RuntimeError("sensor disconnected")

    def info(self):
        return {}

    def shutdown(self) -> None:
        pass


def test_camera_initialization_failure_keeps_service_available_for_status(
    config_service, recording_logger
) -> None:
    camera = CameraService(FailingBackend(), config_service.get(), recording_logger)

    camera.initialize()
    status = camera.status()

    assert status["state"] == "unavailable"
    assert status["available"] is False
    assert "sensor disconnected" in status["initialization_error"]

    try:
        camera.start_preview()
    except CameraUnavailableError as error:
        assert error.status_code == 503
    else:
        raise AssertionError("Unavailable camera unexpectedly started preview")


def test_flask_application_remains_operational_without_camera(config_service) -> None:
    logging = LoggingService(config_service.project_root / "logs" / "cameraq.log")
    camera = CameraService(
        FailingBackend(), config_service.get(), logging.get_logger("camera_service")
    )
    camera.initialize()
    storage = StorageService(config_service, logging.get_logger("storage"))
    capture = CaptureService(camera, storage, config_service, logging.get_logger("capture"))
    system = SystemService(storage, lambda: camera.state, logging.get_logger("system"))
    runtime = RuntimeServices(config_service, logging, storage, camera, capture, system)
    app = create_app(project_root=config_service.project_root, runtime=runtime)

    client = app.test_client()
    status = client.get("/api/status")
    storage_response = client.get("/api/storage/status")
    system_response = client.get("/api/system/status")
    logs_response = client.get("/api/logs")

    assert status.status_code == 200
    assert status.get_json()["data"]["camera_state"] == "unavailable"
    assert storage_response.status_code == 200
    assert system_response.status_code == 200
    assert logs_response.status_code == 200
    runtime.shutdown()
