from __future__ import annotations

import json
from collections import namedtuple

import pytest

from cameraq.errors import CameraQError
from cameraq.storage import StorageService


def mission_arguments() -> dict:
    return {
        "camera": {"model": "Mock Camera"},
        "image_settings": {"width": 640, "height": 480},
        "orientation": {"rotation": 0},
        "capture_settings": {"interval_seconds": 1, "frame_count": 1},
    }


def test_mission_names_are_safe_and_unique(config_service, recording_logger) -> None:
    storage = StorageService(config_service, recording_logger)

    first = storage.create_mission("Tide Test / North", **mission_arguments())
    second = storage.create_mission("Tide Test / North", **mission_arguments())

    assert first["mission_id"].endswith("_tide-test-north")
    assert second["mission_id"].endswith("_tide-test-north-2")
    assert (config_service.project_root / second["storage_path"] / "mission.json").is_file()
    first_metadata = json.loads(
        (config_service.project_root / first["storage_path"] / "mission.json").read_text()
    )
    assert first_metadata["status"] == "cancelled"
    assert first_metadata["ended_at"] is not None


def test_media_commit_and_metadata_update(config_service, recording_logger) -> None:
    storage = StorageService(config_service, recording_logger)
    mission = storage.create_mission("capture", **mission_arguments())
    temporary, final, sequence = storage.allocate_image()
    temporary.write_bytes(b"jpeg-data")

    storage.commit_image(temporary, final)
    storage.update_active(frames_captured=sequence, status="active")

    assert final.read_bytes() == b"jpeg-data"
    metadata = json.loads(
        (config_service.project_root / mission["storage_path"] / "mission.json").read_text()
    )
    assert metadata["frames_captured"] == 1


def test_current_metadata_keeps_duration_and_calculated_frame_count(
    config_service, recording_logger
) -> None:
    storage = StorageService(config_service, recording_logger)
    mission = storage.create_mission(
        "duration",
        mission_type="timelapse",
        camera={"model": "Mock Camera"},
        image_settings={"width": 640, "height": 480},
        orientation={"rotation": 0},
        capture_settings={
            "interval_seconds": 20,
            "duration_seconds": 2400,
            "duration_hours": 0,
            "duration_minutes": 40,
            "exposure_time_seconds": 10,
            "output_frame_rate": 10,
            "calculated_frame_count": 120,
            "capture_span_seconds": 2380,
            "estimated_video_duration_seconds": 12,
        },
    )
    metadata = storage.update_active(
        status="scheduled", capture_settings=mission["capture_settings"]
    )

    assert metadata["schema_version"] == 8
    assert metadata["exposure_changes"] == []
    assert metadata["requested_duration_seconds"] == 2400
    assert metadata["requested_duration_hours"] == 0
    assert metadata["requested_duration_minutes"] == 40
    assert metadata["requested_frame_count"] == 120
    assert metadata["calculated_requested_frame_count"] == 120
    assert metadata["capture_span_seconds"] == 2380
    assert metadata["estimated_video_duration_seconds"] == 12
    assert metadata["final_mission_state"] is None
    assert metadata["frame_capture_completed"] is False
    assert metadata["preview_video_state"] == "awaiting_capture"
    assert metadata["completed_early"] is False
    assert metadata["user_stopped"] is False
    assert metadata["stop_requested_at"] is None


@pytest.mark.parametrize("terminal_status", ["completed", "cancelled", "failed"])
def test_terminal_missions_reject_additional_frames(
    config_service, recording_logger, terminal_status
) -> None:
    storage = StorageService(config_service, recording_logger)
    storage.create_mission("closed", **mission_arguments())
    storage.update_active(status=terminal_status)

    with pytest.raises(CameraQError) as raised:
        storage.allocate_image()

    assert raised.value.code == "mission_closed"


def test_low_storage_warning_uses_configured_threshold(
    config_service, recording_logger, monkeypatch
) -> None:
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr("cameraq.storage.service.shutil.disk_usage", lambda _: usage(10000, 9500, 500))
    storage = StorageService(config_service, recording_logger)

    status = storage.status()

    assert status["warning"] is True
    assert status["percent_used"] == 95.0
    assert any(level == "warning" for level, _message in recording_logger.messages)
