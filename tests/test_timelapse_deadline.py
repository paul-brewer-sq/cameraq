from __future__ import annotations

import threading
import time
from dataclasses import asdict
from datetime import datetime, timedelta

from cameraq.camera.mock_backend import MockCameraBackend
from cameraq.camera.service import CameraService
from cameraq.capture import CaptureService
from cameraq.config import TimelapseConfig
from cameraq.storage import StorageService
from conftest import SuccessfulFFmpegProcess


class FakeClock:
    def __init__(self, wall: datetime, monotonic: float = 0.0) -> None:
        self._lock = threading.RLock()
        self.wall = wall
        self.monotonic_value = monotonic
        self.wait_entered = threading.Event()
        self.release_wait = threading.Event()
        self.hold_next_wait = False

    def now(self) -> datetime:
        with self._lock:
            return self.wall

    def monotonic(self) -> float:
        with self._lock:
            return self.monotonic_value

    def advance(self, seconds: float) -> None:
        with self._lock:
            self.wall += timedelta(seconds=seconds)
            self.monotonic_value += seconds

    def wait(self, event: threading.Event, timeout: float) -> bool:
        if event.is_set():
            return True
        if timeout > 0 and self.hold_next_wait:
            self.hold_next_wait = False
            self.wait_entered.set()
            assert self.release_wait.wait(2)
        if timeout > 0:
            self.advance(timeout)
            time.sleep(0)
        return event.is_set()


def make_services(
    config_service,
    recording_logger,
    clock: FakeClock,
    *,
    capture_delay_seconds: float = 0.0,
    setup_delay_seconds: float = 0.0,
):
    backend = MockCameraBackend()
    camera = CameraService(backend, config_service.get(), recording_logger)
    camera.initialize()
    capture_starts: list[float] = []
    original_capture = backend.capture_file
    original_begin = camera.begin_timelapse

    def record_capture(path) -> None:
        capture_starts.append(clock.monotonic())
        if capture_delay_seconds:
            clock.advance(capture_delay_seconds)
        original_capture(path)

    def delayed_begin(exposure_time_seconds: float = 0.0) -> None:
        if setup_delay_seconds:
            clock.advance(setup_delay_seconds)
        original_begin(exposure_time_seconds)

    backend.capture_file = record_capture
    camera.begin_timelapse = delayed_begin
    storage = StorageService(config_service, recording_logger)
    capture = CaptureService(
        camera,
        storage,
        config_service,
        recording_logger,
        now_provider=clock.now,
        monotonic_provider=clock.monotonic,
        wait_provider=clock.wait,
        scheduler_poll_seconds=0.01,
        ffmpeg_locator=lambda _name: "/usr/bin/ffmpeg",
        preview_process_factory=SuccessfulFFmpegProcess,
    )
    return camera, storage, capture, capture_starts


def wait_for_terminal(capture: CaptureService, timeout: float = 3) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = capture.status()
        if status["state"] not in {
            "scheduled",
            "running",
            "recovering_camera",
            "stopping",
            "generating_preview",
        }:
            return status
        time.sleep(0.005)
    raise AssertionError(f"Mission did not become terminal: {capture.status()}")


def test_immediate_deadline_not_estimated_frames_controls_completion(
    config_service, recording_logger
) -> None:
    clock = FakeClock(datetime(2026, 7, 27, 12, 0).astimezone())
    camera, storage, capture, starts = make_services(
        config_service, recording_logger, clock
    )

    capture.start_timelapse(
        mission_name="deadline",
        interval_seconds=3,
        duration_seconds=10,
        exposure_time_seconds=0,
    )
    terminal = wait_for_terminal(capture)
    metadata = storage.active()

    assert starts == [0.0, 3.0, 6.0, 9.0]
    assert terminal["captured_frames"] == 4
    assert terminal["estimated_frames"] == 4
    assert terminal["completion_reason"] == "scheduled_duration_reached"
    assert clock.monotonic() == 10.0
    assert metadata["stop_at"] == terminal["stop_at"]
    assert metadata["actual_completed_at"] is not None
    capture.shutdown()
    camera.shutdown()


def test_immediate_duration_starts_before_camera_setup(
    config_service, recording_logger
) -> None:
    clock = FakeClock(datetime(2026, 7, 27, 12, 0).astimezone())
    camera, storage, capture, starts = make_services(
        config_service,
        recording_logger,
        clock,
        setup_delay_seconds=4,
    )

    capture.start_timelapse(
        mission_name="setup-latency",
        interval_seconds=3,
        duration_seconds=10,
    )
    terminal = wait_for_terminal(capture)
    metadata = storage.active()

    assert datetime.fromisoformat(metadata["actual_start_at"]) == clock.wall - timedelta(
        seconds=10
    )
    assert (
        datetime.fromisoformat(metadata["stop_at"])
        - datetime.fromisoformat(metadata["actual_start_at"])
    ).total_seconds() == 10
    assert starts == [6.0, 9.0]
    assert terminal["skipped_capture_slots"] == 2
    capture.shutdown()
    camera.shutdown()


def test_slow_capture_skips_slots_without_catchup_or_extension(
    config_service, recording_logger
) -> None:
    clock = FakeClock(datetime(2026, 7, 27, 12, 0).astimezone())
    camera, storage, capture, starts = make_services(
        config_service,
        recording_logger,
        clock,
        capture_delay_seconds=5,
    )

    capture.start_timelapse(
        mission_name="slow",
        interval_seconds=2,
        duration_seconds=10,
    )
    terminal = wait_for_terminal(capture)
    metadata = storage.active()

    assert starts == [0.0, 6.0]
    assert all(later > earlier for earlier, later in zip(starts, starts[1:]))
    assert metadata["captured_frames"] == 2
    assert metadata["estimated_frames"] == 5
    assert metadata["skipped_capture_slots"] == 3
    assert clock.monotonic() == 11.0
    assert terminal["completion_reason"] == "scheduled_duration_reached"
    capture.shutdown()
    camera.shutdown()


def test_manual_exposure_that_would_cross_stop_is_not_started(
    config_service, recording_logger
) -> None:
    clock = FakeClock(datetime(2026, 7, 27, 12, 0).astimezone())
    camera, storage, capture, starts = make_services(
        config_service, recording_logger, clock
    )

    capture.start_timelapse(
        mission_name="manual-boundary",
        interval_seconds=9,
        duration_seconds=10,
        exposure_time_seconds=2,
    )
    terminal = wait_for_terminal(capture)

    assert starts == [0.0]
    assert terminal["captured_frames"] == 1
    assert clock.monotonic() == 9.0
    assert storage.active()["completion_reason"] == "scheduled_duration_reached"
    capture.shutdown()
    camera.shutdown()


def test_automatic_frame_started_before_stop_may_finish_afterward(
    config_service, recording_logger
) -> None:
    clock = FakeClock(datetime(2026, 7, 27, 12, 0).astimezone())
    camera, storage, capture, starts = make_services(
        config_service,
        recording_logger,
        clock,
        capture_delay_seconds=2,
    )

    capture.start_timelapse(
        mission_name="automatic-boundary",
        interval_seconds=9,
        duration_seconds=10,
        exposure_time_seconds=0,
    )
    terminal = wait_for_terminal(capture)

    assert starts == [0.0, 9.0]
    assert clock.monotonic() == 11.0
    assert terminal["captured_frames"] == 2
    assert storage.active()["actual_duration_seconds"] == 11.0
    capture.shutdown()
    camera.shutdown()


def test_late_scheduled_start_keeps_original_stop(
    config_service, recording_logger
) -> None:
    clock = FakeClock(datetime(2026, 7, 27, 12, 0).astimezone())
    camera, storage, capture, starts = make_services(
        config_service, recording_logger, clock
    )
    scheduled = clock.now() + timedelta(seconds=100)

    capture.start_timelapse(
        mission_name="late-scheduled",
        interval_seconds=3,
        duration_seconds=10,
        scheduled_start_at=scheduled.isoformat(),
    )
    promised_stop = datetime.fromisoformat(storage.active()["stop_at"])
    clock.advance(105)
    capture._schedule_wake.set()
    terminal = wait_for_terminal(capture)
    metadata = storage.active()

    assert promised_stop == scheduled + timedelta(seconds=10)
    assert datetime.fromisoformat(metadata["actual_start_at"]) == scheduled + timedelta(
        seconds=5
    )
    assert datetime.fromisoformat(metadata["stop_at"]) == promised_stop
    assert starts == [106.0, 109.0]
    assert terminal["skipped_capture_slots"] == 2
    capture.shutdown()
    camera.shutdown()


def create_persisted_running_mission(
    config_service,
    recording_logger,
    *,
    actual_start: datetime,
    stop_at: datetime,
    status: str = "running",
    frames: int = 1,
) -> None:
    config = config_service.get()
    settings = TimelapseConfig(
        interval_seconds=3,
        duration_seconds=10,
        exposure_time_seconds=0,
        output_frame_rate=10,
    )
    storage = StorageService(config_service, recording_logger)
    storage.create_mission(
        "recoverable",
        mission_type="timelapse",
        camera={
            "model": "cameraQ Synthetic Camera",
            "backend": "mock",
            "resolution": asdict(config.image),
        },
        image_settings=asdict(config.image),
        orientation=asdict(config.orientation),
        capture_settings=settings.to_dict(),
    )
    storage.update_active(
        status=status,
        actual_start_at=actual_start.isoformat(),
        stop_at=stop_at.isoformat(),
        requested_duration_seconds=10,
        estimated_frames=settings.estimated_frames,
        frames_captured=frames,
        next_capture_slot_index=frames,
    )


def test_recovery_preserves_stop_and_derives_new_monotonic_deadline(
    config_service, recording_logger
) -> None:
    start = datetime(2026, 7, 27, 12, 0).astimezone()
    create_persisted_running_mission(
        config_service,
        recording_logger,
        actual_start=start,
        stop_at=start + timedelta(seconds=10),
    )
    clock = FakeClock(start + timedelta(seconds=5), monotonic=50)
    clock.hold_next_wait = True
    camera, storage, capture, starts = make_services(
        config_service, recording_logger, clock
    )

    assert clock.wait_entered.wait(2)
    assert capture._stop_deadline_monotonic == 55
    assert datetime.fromisoformat(storage.active()["stop_at"]) == start + timedelta(
        seconds=10
    )
    clock.release_wait.set()
    terminal = wait_for_terminal(capture)

    assert starts == [51.0, 54.0]
    assert terminal["captured_frames"] == 3
    assert terminal["skipped_capture_slots"] == 1
    assert storage.active()["completion_reason"] == "scheduled_duration_reached"
    capture.shutdown()
    camera.shutdown()


def test_recovery_after_stop_captures_nothing(
    config_service, recording_logger
) -> None:
    start = datetime(2026, 7, 27, 12, 0).astimezone()
    create_persisted_running_mission(
        config_service,
        recording_logger,
        actual_start=start,
        stop_at=start + timedelta(seconds=10),
        frames=0,
    )
    clock = FakeClock(start + timedelta(seconds=11), monotonic=20)
    camera, storage, capture, starts = make_services(
        config_service, recording_logger, clock
    )

    terminal = capture.status()

    assert terminal["state"] == "completed"
    assert starts == []
    assert storage.active()["captured_frames"] == 0
    assert storage.active()["completion_reason"] == "scheduled_duration_reached"
    capture.shutdown()
    camera.shutdown()


def test_expired_scheduled_window_captures_nothing(
    config_service, recording_logger
) -> None:
    scheduled = datetime(2026, 7, 27, 12, 0).astimezone()
    create_persisted_running_mission(
        config_service,
        recording_logger,
        actual_start=scheduled,
        stop_at=scheduled + timedelta(seconds=10),
        status="scheduled",
        frames=0,
    )
    storage = StorageService(config_service, recording_logger)
    storage.update_active(
        actual_start_at=None,
        scheduled_start_at=scheduled.isoformat(),
    )
    clock = FakeClock(scheduled + timedelta(seconds=11), monotonic=20)
    camera, restored_storage, capture, starts = make_services(
        config_service, recording_logger, clock
    )

    assert capture.status()["state"] == "completed"
    assert starts == []
    assert (
        restored_storage.active()["completion_reason"]
        == "scheduled_window_expired"
    )
    capture.shutdown()
    camera.shutdown()


def test_user_stop_during_capture_finishes_frame_and_finalizes_once(
    config_service, recording_logger
) -> None:
    clock = FakeClock(datetime(2026, 7, 27, 12, 0).astimezone())
    camera, storage, capture, starts = make_services(
        config_service, recording_logger, clock
    )
    backend = camera._backend
    original_capture = backend.capture_file
    entered = threading.Event()
    release = threading.Event()
    enqueue_calls: list[str] = []
    finalize_calls: list[str] = []
    abort_calls: list[bool] = []
    original_enqueue = capture._preview_video.enqueue
    original_finalize = capture._finalize_capture_phase
    original_abort = camera.abort_active_operation

    def blocked_capture(path) -> None:
        entered.set()
        assert release.wait(2)
        original_capture(path)

    def record_enqueue(mission_id: str, **kwargs) -> None:
        enqueue_calls.append(mission_id)
        original_enqueue(mission_id, **kwargs)

    def record_finalize(**kwargs) -> bool:
        finalize_calls.append(kwargs["completion_reason"])
        return original_finalize(**kwargs)

    def record_abort() -> bool:
        abort_calls.append(True)
        return original_abort()

    backend.capture_file = blocked_capture
    capture._preview_video.enqueue = record_enqueue
    capture._finalize_capture_phase = record_finalize
    camera.abort_active_operation = record_abort
    capture.start_timelapse(
        mission_name="cancel-race",
        interval_seconds=2,
        duration_seconds=10,
    )
    assert entered.wait(2)
    stopping = capture.stop_timelapse()
    repeated = capture.stop_timelapse()
    assert stopping["state"] == repeated["state"] == "stopping"
    assert stopping["remaining_seconds"] == 0
    release.set()
    terminal = wait_for_terminal(capture)
    metadata = storage.active()

    assert starts == [0.0]
    assert terminal["state"] == "completed"
    assert terminal["completion_reason"] == "user_stopped"
    assert terminal["completed_early"] is True
    assert metadata["capture_finalized_at"] is not None
    assert metadata["completion_reason"] == "user_stopped"
    assert metadata["stop_requested_at"] is not None
    assert metadata["actual_completed_at"] is not None
    assert metadata["captured_frames"] == 1
    assert metadata["frame_capture_completed"] is True
    assert metadata["preview_video_state"] == "completed"
    assert finalize_calls == ["user_stopped"]
    assert len(enqueue_calls) == 1
    assert abort_calls == []
    capture.shutdown()
    camera.shutdown()


def test_user_stop_before_first_frame_is_a_clear_zero_frame_cancellation(
    config_service, recording_logger
) -> None:
    wait_entered = threading.Event()
    release_wait = threading.Event()

    def hold_first_wait(event: threading.Event, _timeout: float) -> bool:
        wait_entered.set()
        assert release_wait.wait(2)
        return event.is_set()

    camera = CameraService(MockCameraBackend(), config_service.get(), recording_logger)
    camera.initialize()
    storage = StorageService(config_service, recording_logger)
    capture = CaptureService(
        camera,
        storage,
        config_service,
        recording_logger,
        wait_provider=hold_first_wait,
        ffmpeg_locator=lambda _name: "/usr/bin/ffmpeg",
        preview_process_factory=SuccessfulFFmpegProcess,
    )
    enqueue_calls: list[str] = []
    original_enqueue = capture._preview_video.enqueue

    def record_enqueue(mission_id: str, **kwargs) -> None:
        enqueue_calls.append(mission_id)
        original_enqueue(mission_id, **kwargs)

    capture._preview_video.enqueue = record_enqueue
    started = capture.start_timelapse(
        mission_name="stop-before-frame",
        interval_seconds=10,
        duration_seconds=60,
    )
    assert wait_entered.wait(2)

    assert capture.stop_timelapse()["state"] == "stopping"
    assert capture.stop_timelapse()["state"] == "stopping"
    release_wait.set()
    terminal = wait_for_terminal(capture)
    metadata = storage.mission(started["mission_id"])
    images = list((storage.root / started["mission_id"] / "images").glob("*.jpg"))

    assert terminal["state"] == "cancelled"
    assert terminal["completion_reason"] == "user_stopped"
    assert terminal["user_stopped"] is True
    assert terminal["completed_early"] is False
    assert terminal["frames_captured"] == 0
    assert terminal["preview_video_state"] == "not_available"
    assert "no usable frames" in terminal["preview_video_error"]
    assert metadata["frame_capture_completed"] is False
    assert metadata["preview_generation_queued"] is False
    assert metadata["cancelled_at"] is not None
    assert images == []
    assert enqueue_calls == []
    capture.shutdown()
    camera.shutdown()


def test_capture_finalization_and_preview_queue_are_idempotent(
    config_service, recording_logger
) -> None:
    clock = FakeClock(datetime(2026, 7, 27, 12, 0).astimezone())
    camera, storage, capture, _starts = make_services(
        config_service, recording_logger, clock
    )
    scheduled = clock.now() + timedelta(seconds=100)
    capture.start_timelapse(
        mission_name="finalize-race",
        interval_seconds=3,
        duration_seconds=10,
        scheduled_start_at=scheduled.isoformat(),
    )
    storage.update_active(frames_captured=1)
    settings = TimelapseConfig(
        interval_seconds=3,
        duration_seconds=10,
        exposure_time_seconds=0,
        output_frame_rate=10,
    )
    enqueue_calls: list[str] = []
    original_enqueue = capture._preview_video.enqueue

    def record_enqueue(mission_id: str, **kwargs) -> None:
        enqueue_calls.append(mission_id)
        original_enqueue(mission_id, **kwargs)

    capture._preview_video.enqueue = record_enqueue
    results: list[bool] = []

    def finalize() -> None:
        results.append(
            capture._finalize_capture_phase(
                terminal_state="completed",
                completion_reason="scheduled_duration_reached",
                settings=settings,
            )
        )

    first = threading.Thread(target=finalize)
    second = threading.Thread(target=finalize)
    first.start()
    second.start()
    first.join()
    second.join()

    assert sorted(results) == [False, True]
    assert len(enqueue_calls) == 1
    assert storage.active()["completion_reason"] == "scheduled_duration_reached"
    assert storage.active()["preview_generation_queued"] is True
    status_after_late_stop = capture.stop_timelapse()
    assert status_after_late_stop["state"] in {"generating_preview", "completed"}
    assert len(enqueue_calls) == 1
    capture.shutdown()
    camera.shutdown()


def test_overnight_timeout_rejoins_grid_and_keeps_stop_time(config_service, recording_logger):
    from dataclasses import replace
    import json

    cfg = config_service.get()
    config_service.replace(replace(cfg, reliability=replace(
        cfg.reliability, camera_restart_delay_seconds=1, camera_restart_timeout_seconds=20,
        watchdog_grace_seconds=5, capture_timeout_margin_seconds=5,
    )))
    clock = FakeClock(datetime(2026, 12, 22, 1, 1, 9).astimezone())
    camera, storage, capture, _ = make_services(config_service, recording_logger, clock)
    original = camera._backend.capture_file
    attempts = []

    def capture_image(path):
        attempts.append(clock.monotonic())
        assert camera._backend._exposure_time_seconds == 11
        if len(attempts) == 2:
            clock.advance(60)
            raise TimeoutError("stalled camera")
        if len(attempts) == 3:
            # Fresh sensor startup is longer than the 26 s restart budget.
            clock.advance(56)
            assert capture._progress_deadline_monotonic > clock.monotonic()
        else:
            clock.advance(12)
        original(path)

    camera._backend.capture_file = capture_image
    try:
        started = capture.start_timelapse(mission_name="overnight", interval_seconds=20,
                                          duration_seconds=180, exposure_time_seconds=11)
        terminal = wait_for_terminal(capture)
        metadata = storage.mission(started["mission_id"])
        assert terminal["state"] == "completed"
        assert metadata["stop_at"] == started["stop_at"]
        assert attempts == [0, 20, 100, 160]
        assert clock.monotonic() == 180
        assert metadata["skipped_capture_slots"] == 6
        assert metadata["capture_failures"][0]["slot_index"] == 1
        assert metadata["recovery_attempt_details"][0]["retry_slot"] == 5
        log = config_service.project_root / started["destination"] / "logs/exposure.jsonl"
        assert [json.loads(line)["slot_index"] for line in log.read_text().splitlines()] == [0, 5, 8]
    finally:
        capture.shutdown()
        camera.shutdown()


def test_repeated_timeouts_stop_at_retry_limit(config_service, recording_logger):
    clock = FakeClock(datetime.now().astimezone())
    camera, storage, capture, _ = make_services(config_service, recording_logger, clock)
    attempts = []

    def always_stall(path):
        attempts.append(clock.monotonic())
        raise TimeoutError("stalled during request")

    camera._backend.capture_file = always_stall
    try:
        started = capture.start_timelapse(mission_name="repeat", interval_seconds=20, duration_seconds=300)
        assert wait_for_terminal(capture)["state"] == "failed"
        metadata = storage.mission(started["mission_id"])
        assert attempts == [0, 20, 40, 60]
        assert metadata["failure_code"] == "camera_recovery_exhausted"
        assert "stalled during request" in metadata["failure_message"]
        assert metadata["recovery_attempt_count"] == 3
        assert metadata["skipped_capture_slots"] == 4
    finally:
        capture.shutdown()
        camera.shutdown()


def test_timeout_keeps_adaptive_controller_and_request(config_service, recording_logger):
    import json

    clock = FakeClock(datetime.now().astimezone())
    camera, storage, capture, _ = make_services(config_service, recording_logger, clock)
    original = camera._backend.capture_file
    shutters = []

    def transient_timeout(path):
        shutters.append(camera._backend._exposure_time_seconds)
        if len(shutters) == 2:
            raise TimeoutError("stalled camera")
        original(path)

    camera._backend.capture_file = transient_timeout
    try:
        started = capture.start_timelapse(mission_name="adaptive", interval_seconds=20,
                                          duration_seconds=80, adaptive_exposure=True)
        assert wait_for_terminal(capture)["state"] == "completed"
        log = config_service.project_root / started["destination"] / "logs/adaptive-exposure.jsonl"
        data = [json.loads(line) for line in log.read_text().splitlines()]
        assert [row["slot_index"] for row in data] == [0, 2, 3]
        assert shutters[1] == shutters[2] == data[0]["next_exposure_seconds"] > 0
        assert data[1]["requested_exposure_seconds"] == shutters[2]
        assert data[1]["controller_state"] != "Native metering"
    finally:
        capture.shutdown()
        camera.shutdown()


def test_scheduled_wakeup_jitter_keeps_first_frame_and_original_cadence(
    config_service, recording_logger
) -> None:
    clock = FakeClock(datetime(2026, 12, 22, 12, 0).astimezone())
    camera, storage, capture, starts = make_services(config_service, recording_logger, clock)
    try:
        job = capture.start_timelapse(
            mission_name="scheduled-wake",
            interval_seconds=3,
            duration_seconds=8,
            start_options={"start_mode": "delay", "delay_minutes": 1},
        )
        clock.advance(60.0002)
        capture._schedule_wake.set()
        terminal = wait_for_terminal(capture)
        assert [round(value, 4) for value in starts] == [60.0002, 63.0, 66.0]
        assert terminal["skipped_capture_slots"] == 0
        assert storage.active()["stop_at"] == job["stop_at"]
    finally:
        capture.shutdown()
        camera.shutdown()
