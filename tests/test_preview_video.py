from __future__ import annotations

import json
import signal
import threading
import time
from pathlib import Path
from typing import Any

from cameraq.camera.mock_backend import MockCameraBackend
from cameraq.camera.service import CameraService
from cameraq.capture import CaptureService
from cameraq.capture.preview_video import PreviewVideoService
from cameraq.storage import StorageService
from conftest import SuccessfulFFmpegProcess


def create_timelapse_mission(storage: StorageService) -> dict[str, Any]:
    mission = storage.create_mission(
        "preview-test",
        mission_type="timelapse",
        camera={"model": "Mock Camera", "resolution": {"width": 640, "height": 480}},
        image_settings={"width": 640, "height": 480},
        orientation={"rotation": 0},
        capture_settings={
            "interval_seconds": 1,
            "frame_count": 2,
            "duration_seconds": 2,
            "output_frame_rate": 10,
        },
    )
    images_path = storage.root / mission["mission_id"] / "images"
    (images_path / "frame_000001.jpg").write_bytes(b"jpeg-one")
    (images_path / "frame_000002.jpg").write_bytes(b"jpeg-two")
    storage.update_active(
        status="generating_preview",
        frames_captured=2,
        frame_capture_completed=True,
        preview_video_state="queued",
    )
    return mission


def wait_for_preview(
    storage: StorageService,
    mission_id: str,
    *,
    state: str,
    timeout: float = 3,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        metadata = storage.mission(mission_id)
        if metadata.get("preview_video_state") == state:
            return metadata
        time.sleep(0.01)
    raise AssertionError(storage.mission(mission_id))


def test_ffmpeg_arguments_use_1080p_h264_padding_and_faststart() -> None:
    arguments = PreviewVideoService.ffmpeg_arguments("/usr/bin/ffmpeg")

    assert arguments == [
        "/usr/bin/ffmpeg",
        "-y",
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-framerate",
        "30",
        "-i",
        "frame_%06d.jpg",
        "-vf",
        (
            "scale=1920:1080:force_original_aspect_ratio=decrease,"
            "pad=1920:1080:(ow-iw)/2:(oh-ih)/2"
        ),
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "20",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        "preview_1080p.mp4",
    ]


def test_successful_preview_encoding_updates_mission_metadata(
    config_service, recording_logger
) -> None:
    SuccessfulFFmpegProcess.calls.clear()
    storage = StorageService(config_service, recording_logger)
    service = PreviewVideoService(
        storage,
        recording_logger,
        update_callback=lambda _mission_id, _metadata: None,
        ffmpeg_locator=lambda _name: "/usr/bin/ffmpeg",
        process_factory=SuccessfulFFmpegProcess,
    )
    mission = create_timelapse_mission(storage)

    service.enqueue(mission["mission_id"])
    metadata = wait_for_preview(storage, mission["mission_id"], state="completed")

    output_path = storage.root / mission["mission_id"] / "images" / "preview_1080p.mp4"
    assert output_path.is_file()
    assert metadata["status"] == "completed"
    assert metadata["frame_capture_completed"] is True
    assert metadata["preview_video_filename"] == "preview_1080p.mp4"
    assert metadata["preview_video_path"] == "images/preview_1080p.mp4"
    assert metadata["preview_video_encoding_started_at"]
    assert metadata["preview_video_encoding_completed_at"]
    assert metadata["preview_video_error"] is None
    assert SuccessfulFFmpegProcess.calls[0][1] == output_path.parent
    service.shutdown()


class FailedFFmpegProcess(SuccessfulFFmpegProcess):
    def communicate(self) -> tuple[str, str]:
        self.returncode = 23
        return "", "mock encoder failure"


def test_failed_encoding_preserves_capture_success_and_records_error(
    config_service, recording_logger
) -> None:
    storage = StorageService(config_service, recording_logger)
    service = PreviewVideoService(
        storage,
        recording_logger,
        update_callback=lambda _mission_id, _metadata: None,
        ffmpeg_locator=lambda _name: "/usr/bin/ffmpeg",
        process_factory=FailedFFmpegProcess,
    )
    mission = create_timelapse_mission(storage)
    images_path = storage.root / mission["mission_id"] / "images"

    service.enqueue(mission["mission_id"])
    metadata = wait_for_preview(storage, mission["mission_id"], state="failed")

    assert metadata["status"] == "completed"
    assert metadata["final_mission_state"] == "completed"
    assert metadata["frame_capture_completed"] is True
    assert "status 23" in metadata["preview_video_error"]
    assert "mock encoder failure" in metadata["preview_video_error"]
    assert metadata["errors"][-1] == metadata["preview_video_error"]
    assert sorted(path.name for path in images_path.glob("*.jpg")) == [
        "frame_000001.jpg",
        "frame_000002.jpg",
    ]
    service.shutdown()


def test_missing_ffmpeg_is_handled_without_starting_a_process(
    config_service, recording_logger
) -> None:
    calls: list[Any] = []
    storage = StorageService(config_service, recording_logger)
    service = PreviewVideoService(
        storage,
        recording_logger,
        update_callback=lambda _mission_id, _metadata: None,
        ffmpeg_locator=lambda _name: None,
        process_factory=lambda *args, **kwargs: calls.append((args, kwargs)),
    )
    mission = create_timelapse_mission(storage)

    service.enqueue(mission["mission_id"])
    metadata = wait_for_preview(storage, mission["mission_id"], state="failed")

    assert calls == []
    assert metadata["status"] == "completed"
    assert metadata["frame_capture_completed"] is True
    assert "ffmpeg is not installed or not on PATH" in metadata["preview_video_error"]
    service.shutdown()


def test_valid_existing_output_is_not_regenerated(
    config_service, recording_logger
) -> None:
    calls: list[Any] = []
    storage = StorageService(config_service, recording_logger)
    service = PreviewVideoService(
        storage,
        recording_logger,
        update_callback=lambda _mission_id, _metadata: None,
        ffmpeg_locator=lambda _name: "/usr/bin/ffmpeg",
        process_factory=lambda *args, **kwargs: calls.append((args, kwargs)),
    )
    mission = create_timelapse_mission(storage)
    output_path = storage.preview_video_path(mission["mission_id"])
    existing = b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x08moovexisting"
    output_path.write_bytes(existing)

    service.enqueue(mission["mission_id"])
    metadata = wait_for_preview(storage, mission["mission_id"], state="completed")

    assert calls == []
    assert output_path.read_bytes() == existing
    assert metadata["status"] == "completed"
    service.shutdown()


def test_interrupted_processing_resumes_idempotently_after_restart(
    config_service, recording_logger
) -> None:
    SuccessfulFFmpegProcess.calls.clear()
    storage = StorageService(config_service, recording_logger)
    mission = create_timelapse_mission(storage)
    storage.update_active(preview_video_state="processing")

    service = PreviewVideoService(
        storage,
        recording_logger,
        update_callback=lambda _mission_id, _metadata: None,
        ffmpeg_locator=lambda _name: "/usr/bin/ffmpeg",
        process_factory=SuccessfulFFmpegProcess,
    )
    metadata = wait_for_preview(
        storage, mission["mission_id"], state="completed"
    )

    assert len(SuccessfulFFmpegProcess.calls) == 1
    assert metadata["status"] == "completed"
    assert metadata["frame_capture_completed"] is True
    assert metadata["preview_video_state"] == "completed"
    assert metadata["preview_video_error"] is None
    service.shutdown()


class BlockingFFmpegProcess(SuccessfulFFmpegProcess):
    release = threading.Event()
    started = threading.Event()
    lock = threading.Lock()
    active_count = 0
    maximum_active = 0
    instances: list["BlockingFFmpegProcess"] = []

    def __init__(self, arguments: list[str], *, cwd: Path, **kwargs: Any) -> None:
        super().__init__(arguments, cwd=cwd, **kwargs)
        type(self).instances.append(self)

    def communicate(self) -> tuple[str, str]:
        with type(self).lock:
            type(self).active_count += 1
            type(self).maximum_active = max(
                type(self).maximum_active, type(self).active_count
            )
        type(self).started.set()
        type(self).release.wait(timeout=3)
        result = super().communicate()
        with type(self).lock:
            type(self).active_count -= 1
        return result


def test_only_one_encoder_runs_and_capture_priority_pauses_it(
    config_service, recording_logger
) -> None:
    BlockingFFmpegProcess.release.clear()
    BlockingFFmpegProcess.started.clear()
    BlockingFFmpegProcess.instances.clear()
    BlockingFFmpegProcess.active_count = 0
    BlockingFFmpegProcess.maximum_active = 0
    storage = StorageService(config_service, recording_logger)
    service = PreviewVideoService(
        storage,
        recording_logger,
        update_callback=lambda _mission_id, _metadata: None,
        ffmpeg_locator=lambda _name: "/usr/bin/ffmpeg",
        process_factory=BlockingFFmpegProcess,
    )
    first = create_timelapse_mission(storage)
    service.enqueue(first["mission_id"])
    assert BlockingFFmpegProcess.started.wait(timeout=2)

    second = create_timelapse_mission(storage)
    service.enqueue(second["mission_id"])
    time.sleep(0.05)
    assert len(BlockingFFmpegProcess.instances) == 1

    service.suspend_for_capture()
    service.resume_after_capture()
    assert BlockingFFmpegProcess.instances[0].signals == [
        signal.SIGSTOP,
        signal.SIGCONT,
    ]

    BlockingFFmpegProcess.release.set()
    wait_for_preview(storage, first["mission_id"], state="completed")
    wait_for_preview(storage, second["mission_id"], state="completed")
    assert BlockingFFmpegProcess.maximum_active == 1
    service.shutdown()


def test_new_timelapse_starts_while_previous_preview_is_suspended(
    config_service, recording_logger
) -> None:
    BlockingFFmpegProcess.release.clear()
    BlockingFFmpegProcess.started.clear()
    BlockingFFmpegProcess.instances.clear()
    BlockingFFmpegProcess.active_count = 0
    BlockingFFmpegProcess.maximum_active = 0
    camera = CameraService(
        MockCameraBackend(), config_service.get(), recording_logger
    )
    camera.initialize()
    storage = StorageService(config_service, recording_logger)
    capture = CaptureService(
        camera,
        storage,
        config_service,
        recording_logger,
        ffmpeg_locator=lambda _name: "/usr/bin/ffmpeg",
        preview_process_factory=BlockingFFmpegProcess,
    )

    first = capture.start_timelapse(
        mission_name="first", interval_seconds=0.1, frame_count=1
    )
    assert BlockingFFmpegProcess.started.wait(timeout=2)
    assert capture.status()["state"] == "generating_preview"

    second = capture.start_timelapse(
        mission_name="second", interval_seconds=0.1, frame_count=1
    )
    deadline = time.monotonic() + 2
    while (
        capture.status()["state"] == "running"
        and time.monotonic() < deadline
    ):
        time.sleep(0.01)

    assert second["mission_id"] != first["mission_id"]
    assert capture.status()["frames_captured"] == 1
    assert BlockingFFmpegProcess.instances[0].signals == [
        signal.SIGSTOP,
        signal.SIGCONT,
    ]

    BlockingFFmpegProcess.release.set()
    wait_for_preview(storage, first["mission_id"], state="completed")
    wait_for_preview(storage, second["mission_id"], state="completed")
    assert BlockingFFmpegProcess.maximum_active == 1
    capture.shutdown()
    camera.shutdown()


def test_legacy_mission_metadata_without_preview_fields_still_loads(
    config_service, recording_logger
) -> None:
    mission_path = config_service.resolved_storage_path() / "2026-01-01_000000_legacy"
    images_path = mission_path / "images"
    images_path.mkdir(parents=True)
    (mission_path / "logs").mkdir()
    (images_path / "frame_000001.jpg").write_bytes(b"legacy-jpeg")
    (mission_path / "mission.json").write_text(
        json.dumps(
            {
                "schema_version": 3,
                "mission_id": mission_path.name,
                "mission_type": "timelapse",
                "status": "completed",
                "frames_captured": 1,
                "storage_path": f"data/missions/{mission_path.name}",
                "errors": [],
            }
        ),
        encoding="utf-8",
    )

    storage = StorageService(config_service, recording_logger)

    assert storage.mission(mission_path.name)["frames_captured"] == 1
    assert storage.list_media() == []
