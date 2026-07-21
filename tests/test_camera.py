from __future__ import annotations

import io
from dataclasses import replace
from pathlib import Path

from PIL import Image

from cameraq.camera.mock_backend import MockCameraBackend
from cameraq.camera.orientation import apply_pillow_orientation, transform_flags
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
