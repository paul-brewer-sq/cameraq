from __future__ import annotations

import logging

from cameraq.camera.service import CameraService
from cameraq.logging_service import LoggingService


class FailingCameraBackend:
    def initialize(self, _config) -> None:
        raise RuntimeError("sensor disconnected")

    def info(self):
        return {}


def test_werkzeug_access_logging_is_suppressed(tmp_path, capsys) -> None:
    service = LoggingService(tmp_path / "logs" / "cameraq.log")

    werkzeug = logging.getLogger("werkzeug")
    werkzeug.info('127.0.0.1 - - "GET /api/status HTTP/1.1" 200 -')

    assert werkzeug.getEffectiveLevel() == logging.ERROR
    assert "GET /api/status" not in capsys.readouterr().err
    service.shutdown()


def test_persistent_and_browser_logs_keep_routine_events_off_terminal(
    tmp_path, capsys
) -> None:
    log_path = tmp_path / "logs" / "cameraq.log"
    service = LoggingService(log_path)
    logger = service.get_logger("test")

    logger.info("Routine polling-related event.")
    logger.warning("Operator attention is required.")
    service.file_handler.flush()

    terminal = capsys.readouterr().err
    persistent = log_path.read_text(encoding="utf-8")
    browser_messages = [entry["message"] for entry in service.recent()]
    assert "Routine polling-related event." not in terminal
    assert "Operator attention is required." in terminal
    assert "Routine polling-related event." in persistent
    assert "Operator attention is required." in persistent
    assert browser_messages == [
        "Routine polling-related event.",
        "Operator attention is required.",
    ]
    service.shutdown()


def test_service_console_level_exposes_info_without_changing_other_logs(
    tmp_path, capsys, monkeypatch
) -> None:
    monkeypatch.setenv("CAMERAQ_CONSOLE_LOG_LEVEL", "INFO")
    log_path = tmp_path / "logs" / "cameraq.log"
    service = LoggingService(log_path)
    logger = service.get_logger("service-test")

    logger.info("Journal-visible service event.")
    service.file_handler.flush()

    assert "Journal-visible service event." in capsys.readouterr().err
    assert "Journal-visible service event." in log_path.read_text(encoding="utf-8")
    assert service.recent()[-1]["message"] == "Journal-visible service event."
    service.shutdown()


def test_significant_failures_preserve_stack_traces(tmp_path, capsys) -> None:
    log_path = tmp_path / "logs" / "cameraq.log"
    service = LoggingService(log_path)

    try:
        raise RuntimeError("synthetic failure")
    except RuntimeError:
        service.get_logger("test").exception("Unhandled synthetic exception.")
    service.file_handler.flush()

    terminal = capsys.readouterr().err
    persistent = log_path.read_text(encoding="utf-8")
    browser_message = service.recent()[-1]["message"]
    for output in (terminal, persistent, browser_message):
        assert "Unhandled synthetic exception." in output
        assert "Traceback" in output
        assert "RuntimeError: synthetic failure" in output
    service.shutdown()


def test_camera_initialization_failure_is_visible_on_terminal(
    config_service, tmp_path, capsys
) -> None:
    log_path = tmp_path / "camera-failure.log"
    service = LoggingService(log_path)
    camera = CameraService(
        FailingCameraBackend(), config_service.get(), service.get_logger("camera_service")
    )

    camera.initialize()
    service.file_handler.flush()

    terminal = capsys.readouterr().err
    assert camera.status()["state"] == "unavailable"
    assert "Camera initialization failed: sensor disconnected" in terminal
    assert "Traceback" in terminal
    assert "Camera initialization failed: sensor disconnected" in log_path.read_text(
        encoding="utf-8"
    )
    service.shutdown()


def test_restart_rotation_selection_and_clear_do_not_change_saved_log(tmp_path):
    path = tmp_path / "cameraq.log"
    service = LoggingService(path)
    service.get_logger("camera").warning("before restart\nsecond line")
    service.file_handler.doRollover()
    service.get_logger("camera").info("after rotation")
    service.shutdown()
    unrelated = tmp_path / "unrelated"
    unrelated.write_text("unrelated system output")
    (tmp_path / "cameraq.log.2").symlink_to(unrelated)
    service = LoggingService(path)
    try:
        assert service.recent()[0]["message"] == "before restart\nsecond line"
        text = "".join(service.persisted())
        assert text.index("before restart") < text.index("after rotation")
        assert "unrelated" not in text
        service.clear_view()
        assert not service.recent()
        assert "".join(service.persisted()) == text
        assert service.file_handler.maxBytes == 5 * 1024 * 1024
        assert service.file_handler.backupCount == 3
    finally:
        service.shutdown()
