from __future__ import annotations

import json
import multiprocessing
import time
from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from cameraq.camera.isolated_backend import IsolatedCameraBackend
from cameraq.camera.mock_backend import MockCameraBackend
from cameraq.camera.service import CameraService
from cameraq.capture import CaptureService
from cameraq.errors import CameraQError
from cameraq.storage import StorageService
from conftest import SuccessfulFFmpegProcess


ACTIVE_STATES = {
    "scheduled",
    "running",
    "recovering_camera",
    "stopping",
    "generating_preview",
}


def wait_for_terminal(capture: CaptureService, timeout: float = 8) -> tuple[dict, set[str]]:
    deadline = time.monotonic() + timeout
    seen: set[str] = set()
    while time.monotonic() < deadline:
        status = capture.status()
        seen.add(status["state"])
        if status["state"] not in ACTIVE_STATES:
            return status, seen
        time.sleep(0.005)
    raise AssertionError(f"Mission did not become terminal: {capture.status()}")


def wait_for_preview(
    storage: StorageService,
    mission_id: str,
    *,
    timeout: float = 3,
) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        metadata = storage.mission(mission_id)
        if metadata.get("preview_video_state") in {"completed", "failed"}:
            return metadata
        time.sleep(0.005)
    raise AssertionError(
        f"Preview did not become terminal: {storage.mission(mission_id)}"
    )


def make_isolated_services(
    config_service,
    recording_logger,
    *,
    capture_actions: list[str],
    initialize_actions: list[str] | None = None,
):
    context = multiprocessing.get_context("spawn")
    capture_counter = context.Value("i", 0)
    initialize_counter = context.Value("i", 0)
    backend = IsolatedCameraBackend(
        factory_path=(
            "cameraq.camera.mock_backend:FaultInjectingMockCameraBackend"
        ),
        factory_kwargs={
            "capture_actions": capture_actions,
            "initialize_actions": initialize_actions or [],
            "capture_counter": capture_counter,
            "initialize_counter": initialize_counter,
        },
        multiprocessing_context=context,
    )
    camera = CameraService(backend, config_service.get(), recording_logger)
    camera.initialize()
    storage = StorageService(config_service, recording_logger)
    capture = CaptureService(
        camera,
        storage,
        config_service,
        recording_logger,
        ffmpeg_locator=lambda _name: "/usr/bin/ffmpeg",
        preview_process_factory=SuccessfulFFmpegProcess,
    )
    return camera, storage, capture


def test_stop_during_isolated_capture_keeps_worker_and_finishes_once(
    config_service,
    recording_logger,
) -> None:
    context = multiprocessing.get_context("spawn")
    capture_counter = context.Value("i", 0)
    capture_started = context.Event()
    capture_release = context.Event()
    backend = IsolatedCameraBackend(
        factory_path=(
            "cameraq.camera.mock_backend:FaultInjectingMockCameraBackend"
        ),
        factory_kwargs={
            "capture_actions": ["block", "success"],
            "capture_counter": capture_counter,
            "capture_started_event": capture_started,
            "capture_release_event": capture_release,
        },
        multiprocessing_context=context,
    )
    camera = CameraService(backend, config_service.get(), recording_logger)
    camera.initialize()
    storage = StorageService(config_service, recording_logger)
    capture = CaptureService(
        camera,
        storage,
        config_service,
        recording_logger,
        ffmpeg_locator=lambda _name: "/usr/bin/ffmpeg",
        preview_process_factory=SuccessfulFFmpegProcess,
    )
    finalize_calls: list[str] = []
    enqueue_calls: list[str] = []
    original_finalize = capture._finalize_capture_phase
    original_enqueue = capture._preview_video.enqueue

    def record_finalize(**kwargs) -> bool:
        finalize_calls.append(kwargs["completion_reason"])
        return original_finalize(**kwargs)

    def record_enqueue(mission_id: str, **kwargs) -> None:
        enqueue_calls.append(mission_id)
        original_enqueue(mission_id, **kwargs)

    capture._finalize_capture_phase = record_finalize
    capture._preview_video.enqueue = record_enqueue
    worker_before = backend.info()
    started = capture.start_timelapse(
        mission_name="isolated-stop-race",
        interval_seconds=1,
        duration_seconds=30,
    )
    assert capture_started.wait(2)
    assert backend.info()["worker_active_command"] == "capture_file"

    first_stop = capture.stop_timelapse()
    repeated_stop = capture.stop_timelapse()

    assert first_stop["state"] == repeated_stop["state"] == "stopping"
    during_stop = backend.info()
    assert during_stop["worker_alive"] is True
    assert during_stop["worker_pid"] == worker_before["worker_pid"]
    assert during_stop["worker_generation"] == worker_before["worker_generation"]
    assert capture_counter.value == 1

    capture_release.set()
    terminal, _seen = wait_for_terminal(capture)
    metadata = storage.mission(started["mission_id"])
    images = sorted(
        (config_service.project_root / started["destination"] / "images").glob(
            "frame_*.jpg"
        )
    )

    assert terminal["state"] == "completed"
    assert terminal["completion_reason"] == "user_stopped"
    assert terminal["completed_early"] is True
    assert [image.name for image in images] == ["frame_000001.jpg"]
    assert metadata["captured_frames"] == 1
    assert metadata["preview_video_state"] == "completed"
    assert finalize_calls == ["user_stopped"]
    assert enqueue_calls == [started["mission_id"]]
    assert capture_counter.value == 1
    after_stop = backend.info()
    assert after_stop["worker_alive"] is True
    assert after_stop["worker_pid"] == worker_before["worker_pid"]
    assert not any(
        "Automatic exposure could not be restored" in str(arguments[0])
        for _level, arguments in recording_logger.messages
    )

    camera.start_preview()
    sequence, frame = camera.preview_output.wait_for_frame(0, timeout=2)
    if frame is None:
        _sequence, frame = camera.preview_output.wait_for_frame(
            sequence, timeout=2
        )
    assert frame is not None
    second = capture.start_timelapse(
        mission_name="after-cooperative-stop",
        interval_seconds=1,
        frame_count=1,
    )
    second_terminal, _seen = wait_for_terminal(capture)
    assert second_terminal["state"] == "completed"
    assert storage.mission(second["mission_id"])["captured_frames"] == 1
    assert capture_counter.value == 2
    assert backend.info()["worker_alive"] is True

    capture.shutdown()
    camera.shutdown()
    assert backend.info()["worker_alive"] is False


def test_unexpected_worker_exit_is_reported_then_restarted_for_later_work(
    config_service,
    recording_logger,
    tmp_path: Path,
) -> None:
    context = multiprocessing.get_context("spawn")
    capture_counter = context.Value("i", 0)
    backend = IsolatedCameraBackend(
        factory_path=(
            "cameraq.camera.mock_backend:FaultInjectingMockCameraBackend"
        ),
        factory_kwargs={
            "capture_actions": ["exit", "success"],
            "capture_counter": capture_counter,
        },
        multiprocessing_context=context,
    )
    camera = CameraService(backend, config_service.get(), recording_logger)
    camera.initialize()
    first_generation = backend.info()["worker_generation"]

    with pytest.raises(CameraQError) as failure:
        camera.capture_file(tmp_path / "worker-exit.jpg", timeout_seconds=1)

    assert failure.value.code == "capture_failed"
    assert "worker exited during capture_file" in str(failure.value).lower()
    assert camera.status()["available"] is False
    assert backend.info()["worker_alive"] is False

    camera.start_preview()
    recovered = backend.info()
    assert recovered["worker_alive"] is True
    assert recovered["worker_generation"] == first_generation + 1
    sequence, frame = camera.preview_output.wait_for_frame(0, timeout=2)
    if frame is None:
        _sequence, frame = camera.preview_output.wait_for_frame(
            sequence, timeout=2
        )
    assert frame is not None

    recovered_capture = tmp_path / "worker-recovered.jpg"
    camera.capture_file(recovered_capture, timeout_seconds=1)
    assert recovered_capture.is_file()
    assert recovered_capture.stat().st_size > 0
    assert capture_counter.value == 2

    camera.shutdown()
    assert backend.info()["worker_alive"] is False


def test_application_shutdown_still_terminates_blocked_camera_worker(
    config_service,
    recording_logger,
) -> None:
    context = multiprocessing.get_context("spawn")
    capture_started = context.Event()
    capture_release = context.Event()
    backend = IsolatedCameraBackend(
        factory_path=(
            "cameraq.camera.mock_backend:FaultInjectingMockCameraBackend"
        ),
        factory_kwargs={
            "capture_actions": ["block"],
            "capture_started_event": capture_started,
            "capture_release_event": capture_release,
        },
        multiprocessing_context=context,
    )
    camera = CameraService(backend, config_service.get(), recording_logger)
    camera.initialize()
    storage = StorageService(config_service, recording_logger)
    capture = CaptureService(
        camera,
        storage,
        config_service,
        recording_logger,
        ffmpeg_locator=lambda _name: "/usr/bin/ffmpeg",
        preview_process_factory=SuccessfulFFmpegProcess,
    )
    capture.start_timelapse(
        mission_name="shutdown-boundary",
        interval_seconds=1,
        duration_seconds=30,
    )
    assert capture_started.wait(2)
    assert backend.info()["worker_alive"] is True

    capture.shutdown()
    assert backend.info()["worker_alive"] is False
    camera.shutdown()


def test_native_style_hung_capture_is_killed_and_mission_continues(
    config_service,
    recording_logger,
) -> None:
    camera, storage, capture = make_isolated_services(
        config_service,
        recording_logger,
        capture_actions=["hang", "success", "success"],
    )
    camera.start_preview()
    preview_sequence, preview_frame = camera.preview_output.wait_for_frame(
        0, timeout=2
    )
    if preview_frame is None:
        preview_sequence, preview_frame = camera.preview_output.wait_for_frame(
            preview_sequence,
            timeout=2,
        )
    assert preview_frame is not None

    started = capture.start_timelapse(
        mission_name="hung-worker",
        interval_seconds=1,
        frame_count=3,  # The timed-out slot is lost; never replay it.
    )
    terminal, seen = wait_for_terminal(capture)
    metadata = storage.mission(started["mission_id"])
    images = sorted(
        (config_service.project_root / started["destination"] / "images").glob(
            "frame_*.jpg"
        )
    )

    assert terminal["state"] == "completed"
    assert "recovering_camera" in seen
    assert [image.name for image in images] == [
        "frame_000001.jpg",
        "frame_000002.jpg",
    ]
    assert metadata["frames_captured"] == 2
    assert metadata["capture_failures"][0]["failure_kind"] == "timeout"
    assert metadata["stop_at"] == started["stop_at"]
    assert metadata["skipped_capture_slots"] == 1
    assert metadata["recovery_attempt_details"][0]["retry_slot"] == 1
    log = config_service.project_root / started["destination"] / "logs/exposure.jsonl"
    assert [json.loads(row)["slot_index"] for row in log.read_text().splitlines()] == [1, 2]
    assert metadata["recovery_attempt_count"] == 1, metadata[
        "recovery_attempt_details"
    ]
    assert metadata["recovery_attempt_details"][0]["retry_succeeded"] is True
    assert metadata["last_successful_frame_number"] == 2
    assert camera.status()["worker_generation"] >= 2
    assert camera.preview_active is True
    deadline = time.monotonic() + 2
    recovered_preview = None
    while time.monotonic() < deadline and recovered_preview is None:
        preview_sequence, recovered_preview = camera.preview_output.wait_for_frame(
            preview_sequence,
            timeout=0.25,
        )
    assert recovered_preview is not None
    capture.shutdown()
    camera.shutdown()


def test_restart_deadline_cannot_abort_a_valid_long_retry(config_service, recording_logger):
    camera, _, capture = make_isolated_services(
        config_service, recording_logger, capture_actions=[],
    )
    try:
        capture._monotonic = lambda: 100.0
        capture._progress_deadline_monotonic = 126.0
        capture._capture_operation_started(60.0)
        assert capture._progress_deadline_monotonic > 160.0
        assert capture._capture_deadline_monotonic == 160.0
    finally:
        capture._capture_operation_finished()
        capture.shutdown()
        camera.shutdown()


def test_capture_exception_recovers_and_retries_same_frame_number(
    config_service,
    recording_logger,
) -> None:
    camera, storage, capture = make_isolated_services(
        config_service,
        recording_logger,
        capture_actions=["exception", "success"],
    )

    started = capture.start_timelapse(
        mission_name="exception-recovery",
        interval_seconds=1,
        frame_count=1,
    )
    terminal, _seen = wait_for_terminal(capture)
    metadata = storage.mission(started["mission_id"])
    images = sorted(
        (config_service.project_root / started["destination"] / "images").glob(
            "frame_*.jpg"
        )
    )

    assert terminal["state"] == "completed"
    assert [image.name for image in images] == ["frame_000001.jpg"]
    assert metadata["capture_failures"][0]["failure_code"] == "capture_failed"
    assert metadata["recovery_attempt_count"] == 1
    assert metadata["consecutive_capture_failures"] == 0
    capture.shutdown()
    camera.shutdown()


def test_still_exception_recovers_and_preserves_one_frame_mission(
    config_service,
    recording_logger,
) -> None:
    camera = CameraService(MockCameraBackend(), config_service.get(), recording_logger)
    camera.initialize()
    backend = camera._backend
    original_capture = backend.capture_file
    attempts = 0

    def fail_once(path: Path) -> None:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("Injected still exception")
        original_capture(path)

    backend.capture_file = fail_once
    storage = StorageService(config_service, recording_logger)
    capture = CaptureService(
        camera,
        storage,
        config_service,
        recording_logger,
        ffmpeg_locator=lambda _name: "/usr/bin/ffmpeg",
        preview_process_factory=SuccessfulFFmpegProcess,
    )

    result = capture.capture_still(mission_name="still-recovery")
    metadata = storage.mission(result["mission_id"])

    assert result["frame_number"] == 1
    assert metadata["status"] == "completed"
    assert metadata["frames_captured"] == 1
    assert len(metadata["capture_failures"]) == 1
    assert metadata["recovery_attempt_count"] == 1
    assert metadata["recovery_attempt_details"][0]["retry_succeeded"] is True
    capture.shutdown()
    camera.shutdown()


def test_exhausted_recovery_preserves_frames_and_generates_partial_preview(
    config_service,
    recording_logger,
) -> None:
    camera, storage, capture = make_isolated_services(
        config_service,
        recording_logger,
        capture_actions=[
            "success",
            "exception",
            "exception",
            "exception",
            "exception",
        ],
    )

    started = capture.start_timelapse(
        mission_name="partial",
        interval_seconds=1,
        frame_count=2,
    )
    terminal, seen = wait_for_terminal(capture)
    metadata = wait_for_preview(storage, started["mission_id"])
    images = sorted(
        (config_service.project_root / started["destination"] / "images").glob(
            "frame_*.jpg"
        )
    )
    partial_videos = [
        item
        for item in storage.list_media()
        if item["mission_id"] == started["mission_id"]
    ]

    assert terminal["state"] == "failed"
    assert "recovering_camera" in seen
    assert [image.name for image in images] == ["frame_000001.jpg"]
    assert metadata["status"] == "failed"
    assert metadata["terminal_mission_state"] == "failed"
    assert metadata["failure_code"] == "camera_recovery_exhausted"
    assert metadata["failure_at"] is not None
    assert metadata["capture_ended_at"] is not None
    assert metadata["completed_frame_count"] == 1
    assert metadata["expected_frame_estimate"] == 2
    assert metadata["recovery_attempt_count"] == 3
    assert len(metadata["recovery_attempt_details"]) == 3
    assert len(metadata["capture_failures"]) == 4
    assert metadata["partial_preview"] is True
    assert metadata["preview_video_state"] == "completed"
    assert partial_videos[0]["title"] == "Partial Timelapse Preview"
    assert partial_videos[0]["partial_preview"] is True
    assert storage.preview_video_path(started["mission_id"]).is_file()
    assert storage.video_path(
        started["mission_id"],
        StorageService.PREVIEW_VIDEO_FILENAME,
    ).is_file()
    capture.shutdown()
    camera.shutdown()


def test_recovery_initialization_failures_are_bounded(
    config_service,
    recording_logger,
) -> None:
    camera, storage, capture = make_isolated_services(
        config_service,
        recording_logger,
        capture_actions=["exception"],
        initialize_actions=[
            "success",
            "exception",
            "exception",
            "exception",
        ],
    )

    started = capture.start_timelapse(
        mission_name="restart-failures",
        interval_seconds=1,
        frame_count=1,
    )
    terminal, _seen = wait_for_terminal(capture)
    metadata = storage.mission(started["mission_id"])

    assert terminal["state"] == "failed"
    assert metadata["recovery_attempt_count"] == 3
    assert len(metadata["recovery_attempt_details"]) == 3
    assert all(
        not detail["camera_reinitialized"]
        for detail in metadata["recovery_attempt_details"]
    )
    assert metadata["preview_video_state"] == "not_available"
    capture.shutdown()
    camera.shutdown()


def test_recovering_mission_restart_resumes_with_original_window(
    config_service,
    recording_logger,
) -> None:
    config = config_service.get()
    storage = StorageService(config_service, recording_logger)
    mission = storage.create_mission(
        "restart-during-recovery",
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
        capture_settings=config.timelapse.to_dict(),
    )
    mission_path = config_service.project_root / mission["storage_path"]
    (mission_path / "images" / "frame_000001.jpg").write_bytes(b"valid-frame")
    storage.update_active(
        status="recovering_camera",
        started_at=(
            datetime.now().astimezone() - timedelta(seconds=1)
        ).isoformat(),
        stop_at=(
            datetime.now().astimezone() + timedelta(seconds=2)
        ).isoformat(),
        frames_captured=1,
        recovery_attempt_count=1,
    )

    camera = CameraService(MockCameraBackend(), config, recording_logger)
    camera.initialize()
    restored_storage = StorageService(config_service, recording_logger)
    capture = CaptureService(
        camera,
        restored_storage,
        config_service,
        recording_logger,
        ffmpeg_locator=lambda _name: "/usr/bin/ffmpeg",
        preview_process_factory=SuccessfulFFmpegProcess,
    )
    terminal, _seen = wait_for_terminal(capture)
    metadata = wait_for_preview(restored_storage, mission["mission_id"])

    assert terminal["state"] == "completed"
    assert metadata["completion_reason"] == "scheduled_duration_reached"
    assert metadata["completed_frame_count"] >= 1
    assert metadata["partial_preview"] is False
    assert metadata["preview_video_state"] == "completed"
    capture.shutdown()
    camera.shutdown()


def test_failed_partial_preview_job_resumes_after_service_restart(
    config_service,
    recording_logger,
) -> None:
    config = config_service.get()
    storage = StorageService(config_service, recording_logger)
    mission = storage.create_mission(
        "failed-partial-restart",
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
        capture_settings=config.timelapse.to_dict(),
    )
    storage.update_active(
        status="failed",
        ended_at=time.strftime("%Y-%m-%dT%H:%M:%S"),
        frames_captured=1,
        completed_frame_count=1,
        expected_frame_estimate=2,
        failure_code="camera_recovery_exhausted",
        failure_message="Camera recovery failed.",
        partial_preview=True,
        preview_video_state="processing",
    )

    camera = CameraService(MockCameraBackend(), config, recording_logger)
    camera.initialize()
    capture = CaptureService(
        camera,
        storage,
        config_service,
        recording_logger,
        ffmpeg_locator=lambda _name: "/usr/bin/ffmpeg",
        preview_process_factory=SuccessfulFFmpegProcess,
    )
    metadata = wait_for_preview(storage, mission["mission_id"])

    assert metadata["status"] == "failed"
    assert metadata["terminal_mission_state"] == "failed"
    assert metadata["partial_preview"] is True
    assert metadata["preview_video_state"] == "completed"
    capture.shutdown()
    camera.shutdown()


def test_ten_second_exposure_has_exposure_aware_watchdog_deadline(
    config_service,
    recording_logger,
) -> None:
    camera = CameraService(MockCameraBackend(), config_service.get(), recording_logger)
    camera.initialize()
    storage = StorageService(config_service, recording_logger)
    capture = CaptureService(
        camera,
        storage,
        config_service,
        recording_logger,
        ffmpeg_locator=lambda _name: "/usr/bin/ffmpeg",
        preview_process_factory=SuccessfulFFmpegProcess,
    )

    assert capture._capture_timeout_seconds(10) > 50
    started = capture.start_timelapse(
        mission_name="long-exposure",
        interval_seconds=10,
        duration_seconds=10,
        exposure_time_seconds=10,
    )
    terminal, _seen = wait_for_terminal(capture)
    metadata = storage.mission(started["mission_id"])

    assert terminal["state"] == "completed"
    assert terminal["frames_captured"] == 0
    assert terminal["completion_reason"] == "scheduled_duration_reached"
    assert metadata["capture_failures"] == []
    assert metadata["watchdog_triggered_at"] is None
    capture.shutdown()
    camera.shutdown()


@pytest.mark.parametrize("faults,expected,skipped", [
    (["success", "unsettled", "success", "success"], "completed", 1),
    (["unsettled", "success", "unsettled", "success"], "completed", 2),
    (["success"] + ["unsettled"] * 6, "failed", 4),
])
def test_exposure_faults_skip_slots_without_worker_restart(
    config_service, recording_logger, faults, expected, skipped
):
    camera, storage, capture = make_isolated_services(
        config_service, recording_logger, capture_actions=faults
    )
    try:
        job = capture.start_timelapse(mission_name="controls", interval_seconds=0.2,
                                      frame_count=len(faults))
        terminal, seen = wait_for_terminal(capture)
        m = storage.mission(job["mission_id"])
        assert terminal["state"] == expected
        assert "recovering_camera" not in seen and m["recovery_attempt_count"] == 0
        assert m["stop_at"] == job["stop_at"]
        assert m["skipped_capture_slots"] == skipped
        failures = m["capture_failures"]
        assert [e["slot_index"] for e in failures] == [
            i for i, fault in enumerate(faults) if fault == "unsettled"
        ][:skipped]
        assert all(e["failure_kind"] == "exposure_control" for e in failures)
        if expected == "completed":
            assert m["captured_frames"] == len(faults) - skipped
            assert not m["consecutive_capture_failures"]
        else:
            assert m["failure_code"] == "exposure_control_exhausted"
            assert m["captured_frames"] == 1 and m["partial_preview"]
    finally:
        capture.shutdown()
        camera.shutdown()


def test_image_commit_failure_does_not_cycle_camera(config_service, recording_logger, monkeypatch):
    camera, storage, capture = make_isolated_services(
        config_service, recording_logger, capture_actions=["success"]
    )
    def disk_full(*args):
        raise OSError("No space left on device")

    try:
        monkeypatch.setattr(storage, "commit_image", disk_full)
        capture.start_timelapse(mission_name="write-error", interval_seconds=1, frame_count=2)
        job, seen = wait_for_terminal(capture)
        assert job["state"] == "failed"
        assert job["failure_code"] == "storage_write_failed"
        assert job["recovery_attempt_count"] == 0 and "recovering_camera" not in seen
        assert job["captured_frames"] == 0
    finally:
        capture.shutdown()
        camera.shutdown()
