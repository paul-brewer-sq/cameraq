from __future__ import annotations

import json
import time
from datetime import datetime, timedelta

import pytest

from cameraq.camera.mock_backend import MockCameraBackend
from cameraq.camera.service import CameraService
from cameraq.capture import CaptureService
from cameraq.errors import CameraQError, ConfigurationError, StateConflictError
from cameraq.storage import StorageService


def make_capture_services(config_service, recording_logger, **capture_options):
    camera = CameraService(MockCameraBackend(), config_service.get(), recording_logger)
    camera.initialize()
    storage = StorageService(config_service, recording_logger)
    capture = CaptureService(
        camera, storage, config_service, recording_logger, **capture_options
    )
    return camera, storage, capture


class FakeClock:
    def __init__(self, current: datetime) -> None:
        self.current = current

    def __call__(self) -> datetime:
        return self.current

    def advance(self, **delta) -> None:
        self.current += timedelta(**delta)


def wait_for_terminal(capture: CaptureService, timeout: float = 3) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = capture.status()
        if status["state"] not in {"running", "stopping"}:
            return status
        time.sleep(0.01)
    raise AssertionError(f"Time-lapse did not stop: {capture.status()}")


def wait_for_state(capture: CaptureService, selected: str, timeout: float = 3) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = capture.status()
        if status["state"] == selected:
            return status
        time.sleep(0.01)
    raise AssertionError(f"Time-lapse did not reach {selected}: {capture.status()}")


def test_mission_event_time_uses_friendly_local_format() -> None:
    local_zone = datetime.now().astimezone().tzinfo
    value = datetime(2026, 7, 20, 20, 30, 0, tzinfo=local_zone)

    formatted = CaptureService._format_local_event_time(value)

    assert formatted.startswith("July 20, 2026 at 8:30:00 PM ")
    assert formatted.endswith(value.astimezone().tzname())


def test_still_capture_auto_creates_default_mission(config_service, recording_logger) -> None:
    camera, storage, capture = make_capture_services(config_service, recording_logger)

    result = capture.capture_still()

    assert result["frame_number"] == 1
    assert result["mission_id"].endswith("_still-capture")
    assert result["path"].endswith("/images/frame_000001.jpg")
    assert result["mission_path"] in result["path"]
    assert (config_service.project_root / result["path"]).is_file()
    assert storage.active()["frames_captured"] == 1
    assert storage.active()["mission_type"] == "still"
    assert storage.active()["status"] == "completed"
    assert storage.active()["started_at"] is not None
    assert storage.active()["ended_at"] is not None
    capture.shutdown()
    camera.shutdown()


def test_each_still_capture_gets_a_new_one_frame_mission(
    config_service, recording_logger
) -> None:
    camera, storage, capture = make_capture_services(config_service, recording_logger)

    first = capture.capture_still(mission_name="single")
    second = capture.capture_still(mission_name="single")

    assert first["mission_id"] != second["mission_id"]
    assert first["mission_path"] != second["mission_path"]
    assert first["frame_number"] == second["frame_number"] == 1
    assert first["path"].endswith("/images/frame_000001.jpg")
    assert second["path"].endswith("/images/frame_000001.jpg")
    first_metadata = json.loads(
        (config_service.project_root / first["mission_path"] / "mission.json").read_text()
    )
    assert first_metadata["status"] == "completed"
    assert first_metadata["frames_captured"] == 1
    assert storage.active()["mission_id"] == second["mission_id"]
    capture.shutdown()
    camera.shutdown()


def test_timelapse_completes_without_blocking_caller(config_service, recording_logger) -> None:
    camera, storage, capture = make_capture_services(config_service, recording_logger)

    initial = capture.start_timelapse(
        mission_name="short run", interval_seconds=0.1, frame_count=3
    )
    terminal = wait_for_terminal(capture)

    assert initial["state"] == "running"
    assert terminal["state"] == "completed"
    assert terminal["frames_captured"] == 3
    assert storage.active()["status"] == "completed"
    assert camera.state == "idle"
    capture.shutdown()
    camera.shutdown()


def test_each_timelapse_gets_a_new_mission_and_restarts_frame_numbering(
    config_service, recording_logger
) -> None:
    camera, storage, capture = make_capture_services(config_service, recording_logger)
    planned = capture.create_mission("planned")

    first = capture.start_timelapse(
        mission_name="repeated", interval_seconds=0.1, frame_count=2
    )
    first_terminal = wait_for_terminal(capture)
    second = capture.start_timelapse(
        mission_name="repeated", interval_seconds=0.1, frame_count=2
    )
    second_terminal = wait_for_terminal(capture)

    assert planned["mission_id"] not in {first["mission_id"], second["mission_id"]}
    assert first["mission_id"] != second["mission_id"]
    assert first["destination"] != second["destination"]
    assert first_terminal["frames_captured"] == second_terminal["frames_captured"] == 2
    for destination in (first["destination"], second["destination"]):
        images = sorted((config_service.project_root / destination / "images").iterdir())
        assert [image.name for image in images] == ["frame_000001.jpg", "frame_000002.jpg"]

    first_metadata = json.loads(
        (config_service.project_root / first["destination"] / "mission.json").read_text()
    )
    assert first_metadata["mission_type"] == "timelapse"
    assert first_metadata["status"] == "completed"
    assert first_metadata["frames_captured"] == 2
    assert first_metadata["ended_at"] is not None
    assert storage.active()["mission_id"] == second["mission_id"]
    capture.shutdown()
    camera.shutdown()


def test_cancelled_timelapse_is_not_reused(config_service, recording_logger) -> None:
    camera, storage, capture = make_capture_services(config_service, recording_logger)
    cancelled = capture.start_timelapse(
        mission_name="cancelled", interval_seconds=60, frame_count=100
    )
    deadline = time.monotonic() + 2
    while capture.status()["frames_captured"] == 0 and time.monotonic() < deadline:
        time.sleep(0.01)
    capture.stop_timelapse()
    assert wait_for_terminal(capture)["state"] == "cancelled"

    replacement = capture.start_timelapse(
        mission_name="replacement", interval_seconds=0.1, frame_count=1
    )
    assert wait_for_terminal(capture)["state"] == "completed"

    assert replacement["mission_id"] != cancelled["mission_id"]
    assert replacement["destination"] != cancelled["destination"]
    assert (
        config_service.project_root / replacement["destination"] / "images" / "frame_000001.jpg"
    ).is_file()
    cancelled_metadata = json.loads(
        (config_service.project_root / cancelled["destination"] / "mission.json").read_text()
    )
    assert cancelled_metadata["status"] == "cancelled"
    assert cancelled_metadata["frames_captured"] == 1
    capture.shutdown()
    camera.shutdown()


def test_timelapse_stop_interrupts_long_interval(config_service, recording_logger) -> None:
    camera, storage, capture = make_capture_services(config_service, recording_logger)
    capture.start_timelapse(mission_name="cancel", interval_seconds=60, frame_count=100)
    deadline = time.monotonic() + 2
    while capture.status()["frames_captured"] == 0 and time.monotonic() < deadline:
        time.sleep(0.01)

    started = time.monotonic()
    capture.stop_timelapse()
    terminal = wait_for_terminal(capture)

    assert terminal["state"] == "cancelled"
    assert time.monotonic() - started < 1
    assert storage.active()["status"] == "cancelled"
    capture.shutdown()
    camera.shutdown()


def test_running_timelapse_reports_backend_remaining_time_and_eta(
    config_service, recording_logger
) -> None:
    camera, _storage, capture = make_capture_services(config_service, recording_logger)

    started = capture.start_timelapse(
        mission_name="timing", interval_seconds=60, frame_count=4
    )
    deadline = time.monotonic() + 2
    status = started
    while status["frames_captured"] == 0 and time.monotonic() < deadline:
        time.sleep(0.01)
        status = capture.status()

    started_at = datetime.fromisoformat(status["started_at"])
    estimated_at = datetime.fromisoformat(status["estimated_completion_at"])
    assert estimated_at.timestamp() - started_at.timestamp() == 180
    assert 0 <= status["remaining_seconds"] <= 180

    capture.stop_timelapse()
    wait_for_terminal(capture)
    capture.shutdown()
    camera.shutdown()


def test_timelapse_timing_fields_handle_not_started_and_terminal_states(
    config_service, recording_logger
) -> None:
    camera, _storage, capture = make_capture_services(config_service, recording_logger)

    initial = capture.status()
    assert initial["state"] == "not_started"
    assert initial["remaining_seconds"] is None
    assert initial["estimated_completion_at"] is None

    capture.start_timelapse(
        mission_name="completed", interval_seconds=0.1, frame_count=1
    )
    completed = wait_for_terminal(capture)
    assert completed["state"] == "completed"
    assert completed["remaining_seconds"] == 0
    assert completed["estimated_completion_at"] is None

    capture.start_timelapse(
        mission_name="cancelled", interval_seconds=60, frame_count=10
    )
    capture.stop_timelapse()
    cancelled = wait_for_terminal(capture)
    assert cancelled["state"] == "cancelled"
    assert cancelled["remaining_seconds"] is None
    assert cancelled["estimated_completion_at"] is None

    camera._backend.capture_file = lambda _path: (_ for _ in ()).throw(
        RuntimeError("capture failed")
    )
    capture.start_timelapse(
        mission_name="failed", interval_seconds=0.1, frame_count=2
    )
    failed = wait_for_terminal(capture)
    assert failed["state"] == "failed"
    assert failed["remaining_seconds"] is None
    assert failed["estimated_completion_at"] is None

    capture.shutdown()
    camera.shutdown()


def test_future_timelapse_is_persisted_and_transitions_to_running_with_mocked_clock(
    config_service, recording_logger
) -> None:
    clock = FakeClock(datetime.now().astimezone())
    camera, storage, capture = make_capture_services(
        config_service,
        recording_logger,
        now_provider=clock,
        scheduler_poll_seconds=0.01,
    )
    scheduled_for = clock.current + timedelta(hours=1)

    scheduled = capture.start_timelapse(
        mission_name="scheduled",
        interval_seconds=60,
        duration_hours=0,
        duration_minutes=2,
        exposure_time_seconds=1,
        scheduled_start_at=scheduled_for.isoformat(),
    )

    assert scheduled["state"] == "scheduled"
    assert scheduled["started_at"] is None
    assert storage.active()["status"] == "scheduled"
    assert 3599 <= scheduled["starts_in_seconds"] <= 3600
    assert scheduled["server_time"] == clock.current.isoformat(timespec="seconds")
    clock.advance(hours=1)
    capture._schedule_wake.set()
    running = wait_for_state(capture, "running")
    assert running["started_at"] is not None
    assert running["scheduled_start_at"] is not None
    messages = [str(message) for _level, message in recording_logger.messages]
    assert any("Time-lapse scheduled for" in message for message in messages)
    assert any("Scheduled time-lapse started at" in message for message in messages)
    capture.stop_timelapse()
    assert wait_for_terminal(capture)["state"] == "cancelled"
    capture.shutdown()
    camera.shutdown()


def test_past_scheduled_start_is_rejected_without_creating_mission(
    config_service, recording_logger
) -> None:
    camera, storage, capture = make_capture_services(config_service, recording_logger)
    past = datetime.now().astimezone() - timedelta(minutes=1)

    with pytest.raises(CameraQError) as raised:
        capture.start_timelapse(
            mission_name="too-late",
            interval_seconds=1,
            frame_count=2,
            scheduled_start_at=past.isoformat(),
        )

    assert raised.value.code == "scheduled_start_not_future"
    assert storage.active() is None
    capture.shutdown()
    camera.shutdown()


def test_scheduled_mission_can_be_cancelled_and_blocks_duplicate_start(
    config_service, recording_logger
) -> None:
    camera, storage, capture = make_capture_services(config_service, recording_logger)
    future = datetime.now().astimezone() + timedelta(minutes=10)
    capture.start_timelapse(
        mission_name="only-one",
        interval_seconds=5,
        frame_count=2,
        scheduled_start_at=future.isoformat(),
    )

    with pytest.raises(StateConflictError):
        capture.start_timelapse(
            mission_name="duplicate", interval_seconds=1, frame_count=1
        )

    cancelled = capture.stop_timelapse()
    metadata = storage.active()
    assert cancelled["state"] == "cancelled"
    assert metadata["status"] == "cancelled"
    assert metadata["cancelled_at"] is not None
    assert metadata["started_at"] is None
    assert any(
        "Scheduled time-lapse canceled before start." in str(message)
        for _level, message in recording_logger.messages
    )
    capture.shutdown()
    camera.shutdown()


def test_scheduled_mission_survives_capture_service_restart(
    config_service, recording_logger
) -> None:
    camera, _storage, capture = make_capture_services(config_service, recording_logger)
    future = datetime.now().astimezone() + timedelta(minutes=10)
    first = capture.start_timelapse(
        mission_name="restart-safe",
        interval_seconds=5,
        frame_count=2,
        scheduled_start_at=future.isoformat(),
    )
    capture.shutdown()
    camera.shutdown()

    restored_camera, restored_storage, restored_capture = make_capture_services(
        config_service, recording_logger
    )
    restored = restored_capture.status()

    assert restored["state"] == "scheduled"
    assert restored["mission_id"] == first["mission_id"]
    assert restored_storage.active()["status"] == "scheduled"
    restored_capture.stop_timelapse()
    restored_capture.shutdown()
    restored_camera.shutdown()


def test_exposure_validation_applies_to_mission_start(
    config_service, recording_logger
) -> None:
    camera, storage, capture = make_capture_services(config_service, recording_logger)

    with pytest.raises(ConfigurationError, match="Capture Interval"):
        capture.start_timelapse(
            mission_name="invalid-exposure",
            interval_seconds=2,
            frame_count=2,
            exposure_time_seconds=5,
        )

    assert storage.active() is None
    capture.shutdown()
    camera.shutdown()


def test_duration_validation_applies_to_mission_start(
    config_service, recording_logger
) -> None:
    camera, storage, capture = make_capture_services(config_service, recording_logger)

    with pytest.raises(ConfigurationError, match="Mission Duration must be greater than zero"):
        capture.start_timelapse(
            mission_name="zero-duration",
            interval_seconds=2,
            duration_hours=0,
            duration_minutes=0,
        )
    with pytest.raises(ConfigurationError, match="Minutes must be a whole number between 0 and 59"):
        capture.start_timelapse(
            mission_name="invalid-minutes",
            interval_seconds=2,
            duration_hours=0,
            duration_minutes=60,
        )

    assert storage.active() is None
    capture.shutdown()
    camera.shutdown()


def test_new_mission_returns_terminal_timelapse_state_to_idle(
    config_service, recording_logger
) -> None:
    camera, _storage, capture = make_capture_services(config_service, recording_logger)
    capture.start_timelapse(
        mission_name="finished", interval_seconds=0.1, frame_count=1
    )
    assert wait_for_terminal(capture)["state"] == "completed"

    mission = capture.create_mission("next")

    assert mission["status"] == "active"
    assert capture.status()["state"] == "not_started"
    capture.shutdown()
    camera.shutdown()


def test_manual_exposure_is_applied_and_auto_is_restored(
    config_service, recording_logger
) -> None:
    camera, _storage, capture = make_capture_services(config_service, recording_logger)
    capture.start_timelapse(
        mission_name="manual-exposure",
        interval_seconds=60,
        frame_count=2,
        exposure_time_seconds=5,
    )
    wait_for_state(capture, "running")

    assert camera.status()["exposure_time_seconds"] == 5
    capture.stop_timelapse()
    assert wait_for_terminal(capture)["state"] == "cancelled"
    assert camera.status()["exposure_time_seconds"] == 0
    capture.shutdown()
    camera.shutdown()


def test_immediate_and_scheduled_mission_metadata_include_sprint_fields(
    config_service, recording_logger
) -> None:
    camera, storage, capture = make_capture_services(config_service, recording_logger)
    immediate = capture.start_timelapse(
        mission_name="metadata-now",
        interval_seconds=0.1,
        frame_count=1,
        exposure_time_seconds=0.1,
    )
    wait_for_terminal(capture)
    immediate_metadata = json.loads(
        (
            config_service.project_root
            / immediate["destination"]
            / "mission.json"
        ).read_text()
    )

    future = datetime.now().astimezone() + timedelta(minutes=10)
    scheduled = capture.start_timelapse(
        mission_name="metadata-later",
        interval_seconds=5,
        frame_count=3,
        exposure_time_seconds=2,
        scheduled_start_at=future.isoformat(),
    )
    scheduled_metadata = storage.active()

    assert immediate_metadata["scheduled_start_at"] is None
    assert immediate_metadata["started_at"] is not None
    assert immediate_metadata["ended_at"] is not None
    assert immediate_metadata["schema_version"] == 3
    assert immediate_metadata["requested_duration_seconds"] == 0.1
    assert immediate_metadata["requested_duration_hours"] == 0
    assert immediate_metadata["requested_duration_minutes"] == 0
    assert immediate_metadata["actual_duration_seconds"] is not None
    assert immediate_metadata["capture_interval_seconds"] == 0.1
    assert immediate_metadata["exposure_time_seconds"] == 0.1
    assert immediate_metadata["resolution"] == {"width": 640, "height": 480}
    assert immediate_metadata["frame_count"] == 1
    assert immediate_metadata["requested_frame_count"] == 1
    assert immediate_metadata["calculated_requested_frame_count"] == 1
    assert immediate_metadata["capture_span_seconds"] == 0
    assert immediate_metadata["estimated_video_duration_seconds"] == 0.1
    assert immediate_metadata["final_mission_state"] == "completed"
    assert immediate_metadata["cancelled_at"] is None

    assert scheduled_metadata["mission_id"] == scheduled["mission_id"]
    assert scheduled_metadata["status"] == "scheduled"
    assert scheduled_metadata["scheduled_start_at"] is not None
    assert scheduled_metadata["started_at"] is None
    assert scheduled_metadata["ended_at"] is None
    assert scheduled_metadata["requested_duration_seconds"] == 15
    assert scheduled_metadata["requested_duration_hours"] == 0
    assert scheduled_metadata["requested_duration_minutes"] == 0
    assert scheduled_metadata["actual_duration_seconds"] is None
    assert scheduled_metadata["capture_interval_seconds"] == 5
    assert scheduled_metadata["exposure_time_seconds"] == 2
    assert scheduled_metadata["requested_frame_count"] == 3
    assert scheduled_metadata["calculated_requested_frame_count"] == 3
    assert scheduled_metadata["capture_span_seconds"] == 10
    assert scheduled_metadata["estimated_video_duration_seconds"] == 0.3
    assert scheduled_metadata["final_mission_state"] is None
    capture.stop_timelapse()
    capture.shutdown()
    camera.shutdown()
