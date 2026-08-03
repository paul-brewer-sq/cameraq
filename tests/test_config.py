from __future__ import annotations

import json

import pytest

from cameraq.config import (
    AppConfig,
    ImageConfig,
    TimelapseConfig,
    calculate_frame_count,
    mission_duration_seconds,
    validate_timelapse_timing,
)
from cameraq.errors import ConfigurationError


def test_default_capture_jpeg_quality_is_maximum() -> None:
    assert ImageConfig().jpeg_quality == 100


def test_reliability_policy_is_configurable_and_validated(config_data) -> None:
    config_data["reliability"]["watchdog_grace_seconds"] = 12
    config_data["reliability"]["max_recovery_attempts"] = 3

    configured = AppConfig.from_dict(config_data)

    assert configured.reliability.watchdog_grace_seconds == 12
    assert configured.reliability.max_recovery_attempts == 3
    config_data["reliability"]["max_recovery_attempts"] = 0
    with pytest.raises(ConfigurationError, match="max_recovery_attempts"):
        AppConfig.from_dict(config_data)


def test_configuration_update_is_validated_and_persisted(config_service) -> None:
    updated = config_service.propose_image({"width": 1920, "jpeg_quality": 87})
    config_service.replace(updated)

    on_disk = json.loads(config_service.path.read_text(encoding="utf-8"))
    assert on_disk["image"]["width"] == 1920
    assert on_disk["image"]["height"] == 480
    assert on_disk["image"]["jpeg_quality"] == 87


@pytest.mark.parametrize("rotation", [-90, 1, 360, "90", True])
def test_orientation_rejects_invalid_rotation(config_service, rotation) -> None:
    with pytest.raises(ConfigurationError):
        config_service.propose_orientation({"rotation": rotation})


def test_configuration_rejects_non_jpeg_format(config_service) -> None:
    with pytest.raises(ConfigurationError, match="jpeg"):
        config_service.propose_image({"format": "png"})


def test_saved_capture_settings_allow_exposure_longer_than_interval(config_service) -> None:
    saved = config_service.propose_timelapse(
        {"interval_seconds": 5, "exposure_time_seconds": 8}
    )

    assert saved.timelapse.interval_seconds == 5
    assert saved.timelapse.exposure_time_seconds == 8


def test_timelapse_start_timing_rejects_exposure_longer_than_interval() -> None:
    with pytest.raises(
        ConfigurationError,
        match="Timelapse Capture Interval must be greater than or equal to Exposure Time",
    ):
        validate_timelapse_timing(5, 8)

    validate_timelapse_timing(8, 8)


def test_mission_duration_components_convert_to_seconds() -> None:
    assert mission_duration_seconds(0, 40) == 2400
    assert mission_duration_seconds(2, 5) == 7500


@pytest.mark.parametrize(
    ("duration", "interval", "expected"),
    [(2400, 20, 120), (60, 60, 1), (61, 20, 4), (10, 30, 1)],
)
def test_frame_count_is_calculated_without_exceeding_duration(
    duration, interval, expected
) -> None:
    frames = calculate_frame_count(duration, interval)

    assert frames == expected
    assert (frames - 1) * interval < duration


def test_duration_validation_rejects_zero_and_invalid_minutes() -> None:
    with pytest.raises(ConfigurationError, match="Mission Duration must be greater than zero"):
        mission_duration_seconds(0, 0)
    with pytest.raises(ConfigurationError, match="Minutes must be a whole number between 0 and 59"):
        mission_duration_seconds(0, 60)
    with pytest.raises(ConfigurationError, match="Hours must be a whole number zero or greater"):
        mission_duration_seconds(-1, 30)


def test_timelapse_estimates_include_capture_and_video_duration() -> None:
    settings = TimelapseConfig.from_dict(
        {
            "interval_seconds": 20,
            "duration_hours": 0,
            "duration_minutes": 40,
            "exposure_time_seconds": 10,
            "output_frame_rate": 10,
        }
    )

    assert settings.duration_seconds == 2400
    assert settings.frame_count == 120
    assert settings.capture_span_seconds == 2380
    assert settings.estimated_video_duration_seconds == 12


def test_legacy_frame_count_configuration_is_migrated_to_duration() -> None:
    settings = TimelapseConfig.from_dict(
        {"interval_seconds": 20, "frame_count": 120, "exposure_time_seconds": 10}
    )

    assert settings.duration_seconds == 2400
    assert settings.frame_count == 120


def test_duration_configuration_update_is_persisted_with_derived_count(
    config_service,
) -> None:
    updated = config_service.propose_timelapse(
        {
            "interval_seconds": 20,
            "duration_hours": 0,
            "duration_minutes": 40,
            "exposure_time_seconds": 10,
        }
    )
    config_service.replace(updated)
    on_disk = json.loads(config_service.path.read_text(encoding="utf-8"))["timelapse"]

    assert on_disk["duration_seconds"] == 2400
    assert on_disk["duration_hours"] == 0
    assert on_disk["duration_minutes"] == 40
    assert on_disk["calculated_frame_count"] == 120
    assert on_disk["frame_count"] == 120
