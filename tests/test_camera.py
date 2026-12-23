from __future__ import annotations

import io
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from cameraq.camera.mock_backend import MockCameraBackend
from cameraq.camera.orientation import apply_pillow_orientation, transform_flags
from cameraq.camera.picamera2_backend import Picamera2Backend
from cameraq.camera.preview import PreviewOutput
from cameraq.camera.service import CameraService
from cameraq.config import OrientationConfig


def test_orientation_flags_match_picamera_rotation_conventions() -> None:
    assert transform_flags(OrientationConfig(rotation=0)) == (False, False, False)
    assert transform_flags(OrientationConfig(rotation=90)) == (False, True, True)
    assert transform_flags(OrientationConfig(rotation=180)) == (True, True, False)
    assert transform_flags(OrientationConfig(rotation=270)) == (True, False, True)


def test_preview_output_satisfies_picamera_file_output_contract() -> None:
    assert isinstance(PreviewOutput(), io.BufferedIOBase)


def test_pillow_orientation_uses_final_image_coordinates() -> None:
    image = Image.new("L", (2, 3))
    image.putdata([1, 2, 3, 4, 5, 6])

    rotated = apply_pillow_orientation(image, OrientationConfig(rotation=90))
    mirrored = apply_pillow_orientation(
        image, OrientationConfig(rotation=90, horizontal_mirror=True)
    )

    assert rotated.size == (3, 2)
    assert list(rotated.getdata()) == [5, 3, 1, 6, 4, 2]
    assert list(mirrored.getdata()) == [1, 3, 5, 2, 4, 6]


def test_all_orientation_combinations_map_to_a_transform() -> None:
    for rotation in (0, 90, 180, 270):
        for horizontal in (False, True):
            for vertical in (False, True):
                flags = transform_flags(OrientationConfig(rotation, horizontal, vertical))
                assert len(flags) == 3
                assert all(isinstance(flag, bool) for flag in flags)


def test_mock_camera_produces_preview_and_oriented_still(
    config_service, recording_logger, tmp_path: Path
) -> None:
    config = config_service.get()
    config = replace(
        config,
        image=replace(config.image, width=320, height=240),
        orientation=OrientationConfig(rotation=90),
    )
    camera = CameraService(MockCameraBackend(), config, recording_logger)
    camera.initialize()

    camera.start_preview()
    sequence, frame = camera.preview_output.wait_for_frame(0, timeout=1)
    if frame is None:
        sequence, frame = camera.preview_output.wait_for_frame(sequence, timeout=1)
    target = tmp_path / "still.tmp"
    camera.capture_file(target)

    assert sequence > 0
    assert frame is not None and frame.startswith(b"\xff\xd8")
    with Image.open(target) as image:
        assert image.size == (240, 320)
    assert camera.status()["state"] == "previewing"
    assert camera.status()["configured_resolution"] == {"width": 240, "height": 320}
    assert camera.status()["preview_resolution"] == {"width": 240, "height": 320}
    camera.shutdown()


def test_camera_configuration_restarts_active_preview(config_service, recording_logger) -> None:
    camera = CameraService(MockCameraBackend(), config_service.get(), recording_logger)
    camera.initialize()
    camera.start_preview()
    updated = config_service.propose_orientation({"horizontal_mirror": True})

    camera.apply_config(updated)

    assert camera.preview_active is True
    assert camera.status()["settings"]["orientation"]["horizontal_mirror"] is True
    camera.shutdown()


def test_picamera_preview_recovers_once_from_pipeline_broken_pipe(
    config_service, monkeypatch
) -> None:
    class Camera:
        def __init__(self, *, fail_start: bool) -> None:
            self.fail_start = fail_start
            self.encoder_starts = 0
            self.encoder_stops = 0
            self.closed = False

        def start_encoder(self, *_args, **_kwargs) -> None:
            self.encoder_starts += 1

        def stop_encoder(self, _encoder) -> None:
            self.encoder_stops += 1

        def start(self) -> None:
            if self.fail_start:
                raise RuntimeError("Failed to start camera: Broken pipe")

        def close(self) -> None:
            self.closed = True

    first = Camera(fail_start=True)
    replacement = Camera(fail_start=False)
    backend = Picamera2Backend()
    backend._camera = first
    backend._config = config_service.get()

    monkeypatch.setattr(backend, "_new_camera", lambda: replacement)
    monkeypatch.setattr(backend, "configure", lambda _config: None)
    monkeypatch.setattr("cameraq.camera.picamera2_backend.time.sleep", lambda _seconds: None)
    monkeypatch.setitem(
        sys.modules, "picamera2.encoders", SimpleNamespace(MJPEGEncoder=lambda: object())
    )
    monkeypatch.setitem(
        sys.modules, "picamera2.outputs", SimpleNamespace(FileOutput=lambda output: output)
    )

    backend.start_preview(PreviewOutput())

    assert first.encoder_starts == 1
    assert first.encoder_stops == 1
    assert first.closed is True
    assert replacement.encoder_starts == 1
    assert backend._started is True
    assert backend._preview_active is True


def test_picamera_capture_recovery_preserves_manual_exposure(
    config_service, monkeypatch, tmp_path: Path
) -> None:
    class FailingCamera:
        def __init__(self) -> None:
            self.closed = False

        def start(self) -> None:
            raise RuntimeError("Failed to start camera: Broken pipe")

        def close(self) -> None:
            self.closed = True

    class ReplacementCamera:
        def __init__(self) -> None:
            self.controls = []
            self.capture_path: str | None = None
            self.stopped = False

        def set_controls(self, controls) -> None:
            self.controls.append(controls)

        def start(self) -> None:
            pass

        def capture_metadata(self):
            return {"ExposureTime": 10_000_000}

        def capture_file(self, path: str, **_kwargs) -> None:
            self.capture_path = path
            Path(path).write_bytes(b"jpeg")

        def stop(self) -> None:
            self.stopped = True

    first = FailingCamera()
    replacement = ReplacementCamera()
    backend = Picamera2Backend()
    backend._camera = first
    backend._config = config_service.get()
    backend._exposure_time_seconds = 10.0
    target = tmp_path / "capture.jpg"

    monkeypatch.setattr(backend, "_new_camera", lambda: replacement)
    monkeypatch.setattr(backend, "configure", lambda _config: None)
    monkeypatch.setattr("cameraq.camera.picamera2_backend.time.sleep", lambda _seconds: None)

    backend.capture_file(target)

    assert first.closed is True
    assert replacement.controls == [
        {
            "AeEnable": False,
            "ExposureTime": 10_000_000,
            "FrameDurationLimits": (10_000_000, 10_000_000),
        }
    ]
    assert replacement.capture_path == str(target)
    assert replacement.stopped is True
    assert target.read_bytes() == b"jpeg"


def test_picamera_discards_queued_frames_until_manual_exposure_is_active(
    config_service, tmp_path: Path
) -> None:
    class Camera:
        def __init__(self) -> None:
            self.events: list[str] = []
            self.metadata = iter(
                [
                    {"ExposureTime": 10_000},
                    {"ExposureTime": 500_000},
                    {"ExposureTime": 1_500_000},
                ]
            )

        def capture_metadata(self):
            exposure = next(self.metadata)
            self.events.append(f"metadata:{exposure['ExposureTime']}")
            return exposure

        def capture_file(self, path: str, **_kwargs) -> None:
            self.events.append("capture")
            Path(path).write_bytes(b"jpeg")

    camera = Camera()
    backend = Picamera2Backend()
    backend._camera = camera
    backend._config = config_service.get()
    backend._started = True
    backend._exposure_time_seconds = 1.5
    target = tmp_path / "capture.jpg"

    backend.capture_file(target)

    assert camera.events == [
        "metadata:10000",
        "metadata:500000",
        "metadata:1500000",
        "capture",
    ]
    assert target.read_bytes() == b"jpeg"


def test_timelapse_saves_settled_request_and_its_metadata(config_service, tmp_path):
    from unittest.mock import Mock

    for requested, observed, ceiling in (
        (11, [1000, 10_999_990], None),
        (0, [20000, 10000], 0.01),
        (0, [8000], None),
        (15, [15_000_001, 14_999_999], 15),
    ):
        backend = Picamera2Backend()
        backend._config = config_service.get()
        backend._started = True
        camera = backend._camera = Mock()
        requests = [Mock() for _ in observed]
        for request, exposure in zip(requests, observed):
            request.get_metadata.return_value = {
                "ExposureTime": exposure, "AnalogueGain": 1.25, "DigitalGain": 1.1,
            }
        camera.capture_request.side_effect = requests
        backend.set_exposure(requested)
        result = backend.capture_timelapse_file(tmp_path / "test.jpg", ceiling=ceiling)
        assert result["submitted_exposure_us"] == (round((requested or ceiling) * 1e6) if requested or ceiling else None)
        assert result["settling_seconds"] >= 0
        assert result["exposure_verification"] == ("native" if not requested and not ceiling else
            "exact" if observed[-1] == result["submitted_exposure_us"] else "within_tolerance")
        assert {k: result[k] for k in ("actual_exposure_seconds", "analogue_gain", "digital_gain", "settling_frames_discarded")} == {
            "actual_exposure_seconds": observed[-1] / 1e6,
            "analogue_gain": 1.25, "digital_gain": 1.1,
            "settling_frames_discarded": len(requests) - 1,
        }
        for request in requests:
            request.release.assert_called_once()
        for request in requests[:-1]:
            request.save.assert_not_called()
        requests[-1].save.assert_called_once()
        camera.capture_metadata.assert_not_called()
        camera.capture_file.assert_not_called()
        if ceiling and not requested:
            assert camera.set_controls.call_args.args[0]["ExposureTime"] == 10000


def test_imx477_short_exposure_round_trip(config_service, tmp_path):
    """Native metering values can round down by one sensor line on reapplication."""
    from unittest.mock import Mock

    config = config_service.get()
    for target, actual in ((334, 303), (525, 497), (607, 580), (1022, 994), (1050, 1022)):
        backend = Picamera2Backend()
        backend._config = replace(config, image=replace(config.image, width=4056, height=3040))
        backend._info = {"model": "imx477"}
        backend._full_imx477 = True
        backend._exposure_time_seconds = target / 1e6
        backend._started = True
        camera = backend._camera = Mock()
        requests = [Mock() for _ in range(4)]
        for request, exposure in zip(requests, (target - 29, target + 26, target + 1, actual)):
            request.get_metadata.return_value = {"ExposureTime": exposure}
        camera.capture_request.side_effect = requests
        backend.set_exposure(target / 1e6)
        # Use a strict ceiling on the third candidate, even within normal tolerance.
        result = backend.capture_timelapse_file(tmp_path / "frame.jpg", ceiling=target / 1e6)
        assert result["actual_exposure_seconds"] == actual / 1e6
        assert result["settling_frames_discarded"] == 3
        for request in requests:
            request.release.assert_called_once()
        for request in requests[:-1]:
            request.save.assert_not_called()
        requests[-1].save.assert_called_once()
