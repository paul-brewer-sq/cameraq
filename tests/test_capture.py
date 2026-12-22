from __future__ import annotations

import json
import threading
import time
from dataclasses import asdict
from datetime import datetime, timedelta

import pytest

from cameraq.camera.mock_backend import MockCameraBackend
from cameraq.camera.service import CameraService
from cameraq.capture import CaptureService
from cameraq.errors import CameraQError, ConfigurationError, StateConflictError
from cameraq.storage import StorageService
from conftest import SuccessfulFFmpegProcess


def make_capture_services(config_service, recording_logger, **capture_options):
    camera = CameraService(MockCameraBackend(), config_service.get(), recording_logger)
    camera.initialize()
    storage = StorageService(config_service, recording_logger)
    capture_options.setdefault("ffmpeg_locator", lambda _name: "/usr/bin/ffmpeg")
    capture_options.setdefault(
        "preview_process_factory", SuccessfulFFmpegProcess
    )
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
        if status["state"] not in {
            "running",
            "recovering_camera",
            "stopping",
            "generating_preview",
        }:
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
    value = datetime(2026, 7, 20, 20, 30, 0).astimezone()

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


def test_still_capture_applies_manual_exposure_temporarily_and_resumes_preview(
    config_service, recording_logger
) -> None:
    camera, storage, capture = make_capture_services(config_service, recording_logger)
    camera.start_preview()
    backend = camera._backend
    original_set_exposure = backend.set_exposure
    original_capture_file = backend.capture_file
    events = []

    def record_exposure(value: float) -> None:
        events.append(("exposure", value))
        original_set_exposure(value)

    def record_capture(path) -> None:
        events.append(("capture", backend.info()["exposure_time_seconds"]))
        original_capture_file(path)

    backend.set_exposure = record_exposure
    backend.capture_file = record_capture

    result = capture.capture_still(exposure_time_seconds=2.5)

    assert events == [
        ("exposure", 2.5),
        ("capture", 2.5),
        ("exposure", 0.0),
    ]
    assert result["exposure_time_seconds"] == 2.5
    assert storage.active()["exposure_time_seconds"] == 2.5
    assert storage.active()["capture_settings"]["exposure_time_seconds"] == 2.5
    assert camera.preview_active is True
    assert camera.state == "previewing"
    assert camera.status()["exposure_time_seconds"] == 0
    capture.shutdown()
    camera.shutdown()


def test_still_capture_auto_exposure_preserves_existing_capture_behavior(
    config_service, recording_logger
) -> None:
    camera, _storage, capture = make_capture_services(config_service, recording_logger)
    backend = camera._backend

    def unexpected_exposure_change(_value: float) -> None:
        raise AssertionError("Auto still capture unexpectedly changed exposure controls")

    backend.set_exposure = unexpected_exposure_change

    result = capture.capture_still(exposure_time_seconds=0)

    assert result["exposure_time_seconds"] == 0
    assert camera.state == "idle"
    capture.shutdown()
    camera.shutdown()


@pytest.mark.parametrize("exposure_time_seconds", [0, 1, 2])
def test_still_capture_ignores_shorter_saved_timelapse_interval(
    config_service, recording_logger, exposure_time_seconds: float
) -> None:
    updated = config_service.propose_timelapse(
        {
            "interval_seconds": 0.1,
            "exposure_time_seconds": exposure_time_seconds,
        }
    )
    config_service.replace(updated)
    camera, storage, capture = make_capture_services(config_service, recording_logger)

    result = capture.capture_still()

    assert result["exposure_time_seconds"] == exposure_time_seconds
    assert storage.active()["capture_settings"]["interval_seconds"] == 0.1
    assert storage.active()["capture_settings"]["exposure_time_seconds"] == exposure_time_seconds
    assert camera.status()["exposure_time_seconds"] == 0
    capture.shutdown()
    camera.shutdown()


def test_still_capture_uses_saved_exposure_when_no_override_is_supplied(
    config_service, recording_logger
) -> None:
    updated = config_service.propose_timelapse(
        {"interval_seconds": 2, "exposure_time_seconds": 1.5}
    )
    config_service.replace(updated)
    camera, storage, capture = make_capture_services(config_service, recording_logger)

    result = capture.capture_still()

    assert result["exposure_time_seconds"] == 1.5
    assert storage.active()["exposure_time_seconds"] == 1.5
    assert camera.status()["exposure_time_seconds"] == 0
    capture.shutdown()
    camera.shutdown()


def test_failed_manual_still_restores_auto_exposure(
    config_service, recording_logger
) -> None:
    camera, storage, capture = make_capture_services(config_service, recording_logger)
    backend = camera._backend
    original_set_exposure = backend.set_exposure
    exposure_changes = []

    def record_exposure(value: float) -> None:
        exposure_changes.append(value)
        original_set_exposure(value)

    def fail_capture(_path) -> None:
        raise RuntimeError("sensor timed out")

    backend.set_exposure = record_exposure
    backend.capture_file = fail_capture

    with pytest.raises(CameraQError) as raised:
        capture.capture_still(exposure_time_seconds=4)

    assert raised.value.code == "camera_recovery_exhausted"
    assert exposure_changes[0:2] == [4.0, 0.0]
    assert exposure_changes[-1] == 0.0
    assert exposure_changes.count(4.0) == 7
    assert backend.info()["exposure_time_seconds"] == 0
    assert storage.active()["status"] == "failed"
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
    SuccessfulFFmpegProcess.calls.clear()
    camera, storage, capture = make_capture_services(config_service, recording_logger)

    initial = capture.start_timelapse(
        mission_name="short run", interval_seconds=0.1, frame_count=3
    )
    terminal = wait_for_terminal(capture)

    assert initial["state"] == "running"
    assert terminal["state"] == "completed"
    assert terminal["frames_captured"] == 3
    assert storage.active()["status"] == "completed"
    assert storage.active()["frame_capture_completed"] is True
    assert storage.active()["preview_video_state"] == "completed"
    assert SuccessfulFFmpegProcess.calls
    assert camera.state == "idle"
    capture.shutdown()
    camera.shutdown()


def test_preview_failure_keeps_timelapse_capture_completed(
    config_service, recording_logger
) -> None:
    camera, storage, capture = make_capture_services(
        config_service,
        recording_logger,
        ffmpeg_locator=lambda _name: None,
        preview_process_factory=lambda *_args, **_kwargs: None,
    )

    capture.start_timelapse(
        mission_name="no-ffmpeg", interval_seconds=0.1, frame_count=1
    )
    terminal = wait_for_terminal(capture)

    assert terminal["state"] == "completed"
    assert terminal["frame_capture_completed"] is True
    assert terminal["error"] is None
    assert terminal["preview_video_state"] == "failed"
    assert "ffmpeg is not installed" in terminal["preview_video_error"]
    assert storage.active()["status"] == "completed"
    assert storage.active()["final_mission_state"] == "completed"
    capture.shutdown()
    camera.shutdown()


def test_preview_failure_after_early_stop_preserves_successful_frames(
    config_service, recording_logger
) -> None:
    camera, storage, capture = make_capture_services(
        config_service,
        recording_logger,
        ffmpeg_locator=lambda _name: None,
        preview_process_factory=lambda *_args, **_kwargs: None,
    )
    started = capture.start_timelapse(
        mission_name="early-stop-no-ffmpeg",
        interval_seconds=60,
        duration_seconds=600,
    )
    deadline = time.monotonic() + 2
    while capture.status()["frames_captured"] == 0 and time.monotonic() < deadline:
        time.sleep(0.01)

    capture.stop_timelapse()
    terminal = wait_for_terminal(capture)
    metadata = storage.mission(started["mission_id"])
    images = sorted(
        (storage.root / started["mission_id"] / "images").glob("*.jpg")
    )

    assert terminal["state"] == "completed"
    assert terminal["completion_reason"] == "user_stopped"
    assert terminal["completed_early"] is True
    assert terminal["preview_video_state"] == "failed"
    assert "ffmpeg is not installed" in terminal["preview_video_error"]
    assert metadata["status"] == "completed"
    assert metadata["frame_capture_completed"] is True
    assert metadata["captured_frames"] == 1
    assert [path.name for path in images] == ["frame_000001.jpg"]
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
        images = sorted(
            (config_service.project_root / destination / "images").glob("*.jpg")
        )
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


def test_early_stopped_timelapse_is_not_reused(config_service, recording_logger) -> None:
    camera, storage, capture = make_capture_services(config_service, recording_logger)
    stopped = capture.start_timelapse(
        mission_name="stopped-early", interval_seconds=60, frame_count=100
    )
    deadline = time.monotonic() + 2
    while capture.status()["frames_captured"] == 0 and time.monotonic() < deadline:
        time.sleep(0.01)
    capture.stop_timelapse()
    assert wait_for_terminal(capture)["state"] == "completed"

    replacement = capture.start_timelapse(
        mission_name="replacement", interval_seconds=0.1, frame_count=1
    )
    assert wait_for_terminal(capture)["state"] == "completed"

    assert replacement["mission_id"] != stopped["mission_id"]
    assert replacement["destination"] != stopped["destination"]
    assert (
        config_service.project_root / replacement["destination"] / "images" / "frame_000001.jpg"
    ).is_file()
    stopped_metadata = json.loads(
        (config_service.project_root / stopped["destination"] / "mission.json").read_text()
    )
    assert stopped_metadata["status"] == "completed"
    assert stopped_metadata["frames_captured"] == 1
    assert stopped_metadata["completion_reason"] == "user_stopped"
    assert stopped_metadata["completed_early"] is True
    assert stopped_metadata["preview_video_state"] == "completed"
    early_video = next(
        item
        for item in storage.list_media()
        if item.get("mission_id") == stopped["mission_id"]
    )
    assert early_video["title"] == "Timelapse Preview · Stopped Early"
    assert early_video["completed_early"] is True
    assert early_video["completion_reason"] == "user_stopped"
    capture.shutdown()
    camera.shutdown()


def test_timelapse_stop_interrupts_long_interval_and_finalizes(
    config_service, recording_logger
) -> None:
    camera, storage, capture = make_capture_services(config_service, recording_logger)
    capture.start_timelapse(mission_name="cancel", interval_seconds=60, frame_count=100)
    deadline = time.monotonic() + 2
    while capture.status()["frames_captured"] == 0 and time.monotonic() < deadline:
        time.sleep(0.01)

    started = time.monotonic()
    capture.stop_timelapse()
    terminal = wait_for_terminal(capture)

    assert terminal["state"] == "completed"
    assert terminal["completion_reason"] == "user_stopped"
    assert terminal["completed_early"] is True
    assert time.monotonic() - started < 1
    assert storage.active()["status"] == "completed"
    assert storage.active()["preview_video_state"] == "completed"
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
    assert estimated_at.timestamp() - started_at.timestamp() == 240
    assert estimated_at == datetime.fromisoformat(status["stop_at"])
    assert 0 <= status["remaining_seconds"] <= 240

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
    deadline = time.monotonic() + 2
    while capture.status()["frames_captured"] == 0 and time.monotonic() < deadline:
        time.sleep(0.01)
    capture.stop_timelapse()
    completed_early = wait_for_terminal(capture)
    assert completed_early["state"] == "completed"
    assert completed_early["remaining_seconds"] == 0
    assert completed_early["estimated_completion_at"] is None

    camera._backend.capture_file = lambda _path: (_ for _ in ()).throw(
        RuntimeError("capture failed")
    )
    capture.start_timelapse(
        mission_name="failed", interval_seconds=0.1, frame_count=2
    )
    failed = wait_for_terminal(capture)
    assert failed["state"] == "failed"
    assert failed["remaining_seconds"] == 0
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
    deadline = time.monotonic() + 2
    while capture.status()["frames_captured"] == 0 and time.monotonic() < deadline:
        time.sleep(0.01)
    capture.stop_timelapse()
    assert wait_for_terminal(capture)["state"] == "completed"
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
    camera, storage, capture = make_capture_services(config_service, recording_logger)
    future = datetime.now().astimezone() + timedelta(minutes=10)
    first = capture.start_timelapse(
        mission_name="restart-safe",
        interval_seconds=5,
        frame_count=2,
        scheduled_start_at=future.isoformat(),
    )
    # Simulate the previous on-disk schema. Only the mission knows the armed instant.
    legacy = storage.active()["capture_settings"]
    for key in ("start_mode", "delay_hours", "delay_minutes", "time_of_day"):
        legacy.pop(key)
    legacy["scheduled_start_at"] = None
    storage.update_active(capture_settings=legacy)
    capture.shutdown()
    camera.shutdown()

    restored_camera, restored_storage, restored_capture = make_capture_services(
        config_service, recording_logger
    )
    restored = restored_capture.status()

    assert restored["state"] == "scheduled"
    assert restored["mission_id"] == first["mission_id"]
    assert restored_storage.active()["status"] == "scheduled"
    for key in ("scheduled_start_at", "stop_at"):
        assert restored[key] == first[key] == restored_storage.active()[key]
    restored_capture.stop_timelapse()
    restored_capture.shutdown()
    restored_camera.shutdown()


def test_running_mission_is_recovered_after_application_restart(
    config_service, recording_logger
) -> None:
    camera, storage, capture = make_capture_services(config_service, recording_logger)
    config = config_service.get()
    capture.shutdown()
    camera.shutdown()
    mission = storage.create_mission(
        "interrupted",
        mission_type="timelapse",
        camera={
            "model": "cameraQ Synthetic Camera",
            "backend": "mock",
            "resolution": {
                "width": config.image.width,
                "height": config.image.height,
            },
        },
        image_settings=asdict(config.image),
        orientation=asdict(config.orientation),
        capture_settings={
            **config.timelapse.to_dict(),
            "interval_seconds": 10,
            "duration_seconds": 60,
        },
    )
    storage.update_active(
        status="running",
        started_at=datetime.now().astimezone().isoformat(timespec="seconds"),
        frames_captured=3,
    )

    restored_camera, restored_storage, restored_capture = make_capture_services(
        config_service, recording_logger
    )
    restored = restored_capture.status()
    metadata = restored_storage.active()

    assert restored["state"] == "running"
    assert restored["mission_id"] == mission["mission_id"]
    assert restored["frames_captured"] == 3
    assert restored["stop_at"] is not None
    assert metadata["status"] == "running"
    assert metadata["actual_start_at"] == metadata["started_at"]
    restored_capture.stop_timelapse()
    assert wait_for_terminal(restored_capture)["state"] == "completed"
    restored_capture.shutdown()
    restored_camera.shutdown()


def test_exposure_validation_applies_to_mission_start(
    config_service, recording_logger
) -> None:
    camera, storage, capture = make_capture_services(config_service, recording_logger)

    with pytest.raises(
        ConfigurationError,
        match="Timelapse Capture Interval must be greater than or equal to Exposure Time",
    ):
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
    deadline = time.monotonic() + 2
    while capture.status()["frames_captured"] == 0 and time.monotonic() < deadline:
        time.sleep(0.01)
    capture.stop_timelapse()
    assert wait_for_terminal(capture)["state"] == "completed"
    assert camera.status()["exposure_time_seconds"] == 0
    capture.shutdown()
    camera.shutdown()


def test_live_exposure_change_applies_to_next_frame_without_restart(
    config_service,
    recording_logger,
) -> None:
    camera, storage, capture = make_capture_services(
        config_service,
        recording_logger,
    )
    backend = camera._backend
    original_capture_file = backend.capture_file
    first_capture_started = threading.Event()
    release_first_capture = threading.Event()
    frame_exposures: list[float] = []

    def controlled_capture(path) -> None:
        frame_exposures.append(backend.info()["exposure_time_seconds"])
        if len(frame_exposures) == 1:
            first_capture_started.set()
            assert release_first_capture.wait(2)
        original_capture_file(path)

    backend.capture_file = controlled_capture
    started = capture.start_timelapse(
        mission_name="single-folder",
        interval_seconds=0.1,
        frame_count=3,
        exposure_time_seconds=0,
    )
    mission_thread = capture._thread
    assert first_capture_started.wait(2)

    changed = capture.set_live_exposure(
        0.05,
        source_command="cameraq exposure 5",
    )
    assert changed["changed"] is True
    assert changed["old_exposure_time_seconds"] == 0
    assert changed["exposure_time_seconds"] == 0.05
    assert capture._thread is mission_thread
    assert capture.status()["mission_id"] == started["mission_id"]
    release_first_capture.set()

    terminal = wait_for_terminal(capture)
    metadata = storage.active()
    mission_folders = list(
        (config_service.project_root / "data/missions").iterdir()
    )

    assert terminal["state"] == "completed"
    assert terminal["frames_captured"] == 3
    assert frame_exposures == [0.0, 0.05, 0.05]
    assert len(mission_folders) == 1
    assert mission_folders[0].name == started["mission_id"]
    assert metadata["mission_id"] == started["mission_id"]
    assert metadata["exposure_time_seconds"] == 0.05
    assert metadata["capture_settings"]["exposure_time_seconds"] == 0.05
    assert len(metadata["exposure_changes"]) == 1
    assert metadata["exposure_changes"][0]["old"] == "auto"
    assert metadata["exposure_changes"][0]["new"] == 0.05
    assert metadata["exposure_changes"][0]["command"] == "cameraq exposure 5"
    assert any(
        level == "info"
        and message[0]
        == "Exposure changed: %s -> %s. User: %s. Mission: %s."
        and message[1:4] == ("Auto", "0.1 s", "cameraq exposure 5")
        for level, message in recording_logger.messages
    )
    capture.shutdown()
    camera.shutdown()


def test_live_exposure_requires_running_mission(
    config_service,
    recording_logger,
) -> None:
    camera, _storage, capture = make_capture_services(
        config_service,
        recording_logger,
    )

    with pytest.raises(StateConflictError) as raised:
        capture.live_exposure()

    assert raised.value.code == "no_active_mission"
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
        exposure_time_seconds=0.05,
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
    assert immediate_metadata["schema_version"] == 8
    assert immediate_metadata["exposure_changes"] == []
    assert immediate_metadata["requested_duration_seconds"] == 0.1
    assert immediate_metadata["requested_duration_hours"] == 0
    assert immediate_metadata["requested_duration_minutes"] == 0
    assert immediate_metadata["actual_duration_seconds"] is not None
    assert immediate_metadata["capture_interval_seconds"] == 0.1
    assert immediate_metadata["exposure_time_seconds"] == 0.05
    assert immediate_metadata["resolution"] == {"width": 640, "height": 480}
    assert immediate_metadata["frame_count"] == 1
    assert immediate_metadata["requested_frame_count"] == 1
    assert immediate_metadata["calculated_requested_frame_count"] == 1
    assert immediate_metadata["capture_span_seconds"] == 0
    assert immediate_metadata["estimated_video_duration_seconds"] == 0.1
    assert immediate_metadata["final_mission_state"] == "completed"
    assert immediate_metadata["cancelled_at"] is None
    assert immediate_metadata["frame_capture_completed"] is True
    assert immediate_metadata["preview_video_state"] == "completed"
    assert immediate_metadata["preview_video_path"] == "images/preview_1080p.mp4"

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


@pytest.mark.parametrize("choice", [
    {"start_mode": "delay", "delay_minutes": 1},
    {"start_mode": "time_of_day", "time_of_day": "00:00"},
])
def test_autonomous_start_after_restart_keeps_armed_window(
    config_service, recording_logger, choice
):
    clock = FakeClock(datetime(2026, 12, 22, 23, 59).astimezone())
    options = dict(now_provider=clock, scheduler_poll_seconds=0.01)
    camera, storage, capture = make_capture_services(config_service, recording_logger, **options)
    job = capture.start_timelapse(
        mission_name="overnight", interval_seconds=3, duration_seconds=12, start_options=choice
    )
    capture.shutdown()
    camera.shutdown()
    clock.advance(seconds=40)
    camera, storage, capture = make_capture_services(config_service, recording_logger, **options)
    try:
        restored = capture.status()
        assert restored["starts_in_seconds"] == 20
        assert restored["scheduled_start_at"] == job["scheduled_start_at"]
        assert restored["stop_at"] == job["stop_at"]
        clock.advance(seconds=20)
        # No browser, request or manual scheduler wake at the boundary.
        deadline = time.monotonic() + 3
        while not storage.active()["captured_frames"] and time.monotonic() < deadline:
            time.sleep(0.02)
        assert storage.active()["captured_frames"] >= 1
        assert storage.active()["stop_at"] == job["stop_at"]
        capture.stop_timelapse()
        wait_for_terminal(capture)
    finally:
        capture.shutdown()
        camera.shutdown()
