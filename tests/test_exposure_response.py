"""Regression checks for measured IMX477 timing and independently stale frames."""
from unittest.mock import Mock

import pytest

from cameraq.camera.exposure import (
    ExposureControlError, ImageStorageError, matches_exposure, short_exposures,
)
from cameraq.camera.picamera2_backend import Picamera2Backend


@pytest.mark.parametrize("target,actual", [
    (110, 110), (138, 110), (165, 138), (193, 138), (203, 193),
    (303, 276), (304, 303), (331, 303), (332, 303), (334, 303),
    (359, 303), (360, 359), (525, 497), (607, 580), (668, 635),
    (823, 773), (1022, 994), (1050, 1022), (2000, 1989),
    (3000, 2984), (10000, 9976), (50000, 49963), (80000, 79974),
    (85335, 84727), (90000, 89370), (100000, 99373),
    (125000, 124382), (200000, 199327), (333333, 332719),
    (500000, 499383), (750000, 749337), (1000000, 999374),
    (2000000, 1999357), (5000000, 4999334), (11000000, 10999258), (15000000, 14998969),
])
def test_measured_responses(target, actual):
    assert matches_exposure(target, actual, True)
    assert not matches_exposure(target, actual * 2, True)


def test_short_grid_is_bounded_and_rejects_adjacent_stale_bins():
    for requested in range(110, 84728):
        ideal, applied = short_exposures(requested)
        assert requested - 56 <= applied <= ideal <= requested
        assert matches_exposure(requested, applied, True)
    for observed in (276, 302, 304, 332, 333, 359):
        assert not matches_exposure(334, observed, True)
    assert not matches_exposure(334, 303, False)
    assert not matches_exposure(248, 248, True)  # Previous AE reading, still in preview pipeline.
    assert matches_exposure(248, 221, True)
    assert not matches_exposure(360, 303, True)
    assert not matches_exposure(11000000, 10900000, True)
    assert not matches_exposure(11000000, 11000001, True)


def metered_backend(config_service, target, observations, *, live=False):
    backend = Picamera2Backend()
    backend._full_imx477 = True
    backend._started = True
    backend._config = config_service.get()
    backend._camera = Mock()
    if not live:
        backend._exposure_time_seconds = target / 1e6
    backend.set_exposure(target / 1e6)
    requests = []
    for actual, timestamp in observations:
        request = Mock()
        request.get_metadata.return_value = dict(ExposureTime=actual, SensorTimestamp=timestamp,
                                                  FrameDuration=85335, AnalogueGain=1, DigitalGain=1.01)
        requests.append(request)
    backend._camera.capture_request.side_effect = requests
    return backend, requests


def test_stale_after_live_change_and_strict_ceiling(config_service, tmp_path):
    samples = [(303, i) for i in range(1, 10)] + [
        (303, 9), (None, 10), (0, 11), (359, 12), (303, 13)
    ]
    b, requests = metered_backend(config_service, 334, samples, live=True)
    result = b.capture_timelapse_file(tmp_path / "frame.jpg", ceiling=334e-6)
    assert result["actual_exposure_seconds"] == 303e-6
    assert result["submitted_exposure_us"] == 334
    assert result["exposure_verification"] == "sensor_quantized"
    assert result["settling_frames_discarded"] == 13
    assert result["sensor_timestamp_ns"] == 13
    for req in requests[:-1]:
        req.save.assert_not_called()
    requests[-1].save.assert_called_once()
    for req in requests:
        req.release.assert_called_once()


@pytest.mark.parametrize("target,queued,settled", [
    (84728, 84699, 84727),  # Live 84727 -> 84728 from the ascending sweep.
    (100000, 99350, 99373),  # Inside the margin at the upper live sweep limit.
])
def test_live_queue_at_frame_duration_boundary(config_service, tmp_path, target, queued, settled):
    assert matches_exposure(target, queued, True)
    observations = [(queued, i) for i in range(1, 10)] + [(settled, 10)]
    backend, requests = metered_backend(config_service, target, observations, live=True)
    result = backend.capture_timelapse_file(tmp_path / "frame.jpg")
    assert result["actual_exposure_seconds"] == settled / 1e6
    assert result["settling_frames_discarded"] == 9
    for request in requests[:-1]:
        request.save.assert_not_called()
    requests[-1].save.assert_called_once()


def test_mismatched_controls_bounded(config_service, tmp_path, monkeypatch):
    b, requests = metered_backend(config_service, 334, [(1000, i) for i in range(1, 5)])
    ticks = iter([0, 0, 0.5, 1.5, 2.5, 3.5])
    monkeypatch.setattr("cameraq.camera.picamera2_backend.time", Mock(monotonic=lambda: next(ticks)))
    with pytest.raises(ExposureControlError, match="discarded 3"):
        b.capture_timelapse_file(tmp_path / "never.jpg")
    for req in requests[:3]:
        req.release.assert_called_once()
        req.save.assert_not_called()


def test_storage_failure_is_not_exposure_error(config_service, tmp_path):
    b, requests = metered_backend(config_service, 334, [(303, 1)])
    requests[0].save.side_effect = OSError("full disk")
    with pytest.raises(ImageStorageError):
        b.capture_timelapse_file(tmp_path / "never.jpg")
    requests[0].release.assert_called_once()


def test_entire_measured_camera_sweep():
    import csv
    from pathlib import Path

    with Path(__file__).with_name("imx477_response.csv").open() as f:
        values = list(csv.DictReader(f))
    assert len(values) == 243
    for row in values:
        requested, actual = int(row["requested_us"]), int(row["actual_us"])
        assert matches_exposure(requested, actual, True), row
