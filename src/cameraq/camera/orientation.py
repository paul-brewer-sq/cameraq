from __future__ import annotations

from typing import Iterable

from PIL import Image

from cameraq.config import OrientationConfig

Matrix = tuple[int, int, int, int]
IDENTITY: Matrix = (1, 0, 0, 1)
HORIZONTAL: Matrix = (-1, 0, 0, 1)
VERTICAL: Matrix = (1, 0, 0, -1)
TRANSPOSE: Matrix = (0, 1, 1, 0)


def _multiply(left: Matrix, right: Matrix) -> Matrix:
    a, b, c, d = left
    e, f, g, h = right
    return (a * e + b * g, a * f + b * h, c * e + d * g, c * f + d * h)


def _product(items: Iterable[Matrix]) -> Matrix:
    result = IDENTITY
    for item in items:
        result = _multiply(result, item)
    return result


ROTATIONS: dict[int, Matrix] = {
    0: IDENTITY,
    90: (0, 1, -1, 0),
    180: (-1, 0, 0, -1),
    270: (0, -1, 1, 0),
}


def transform_flags(orientation: OrientationConfig) -> tuple[bool, bool, bool]:
    operations = []
    if orientation.vertical_mirror:
        operations.append(VERTICAL)
    if orientation.horizontal_mirror:
        operations.append(HORIZONTAL)
    operations.append(ROTATIONS[orientation.rotation])
    requested = _product(operations)

    for transpose in (False, True):
        for horizontal in (False, True):
            for vertical in (False, True):
                candidate = _product(
                    matrix
                    for enabled, matrix in (
                        (horizontal, HORIZONTAL),
                        (vertical, VERTICAL),
                        (transpose, TRANSPOSE),
                    )
                    if enabled
                )
                if candidate == requested:
                    return horizontal, vertical, transpose
    raise ValueError(f"Unsupported orientation transform: {orientation}")


def apply_pillow_orientation(image: Image.Image, orientation: OrientationConfig) -> Image.Image:
    rotations = {
        0: None,
        90: Image.Transpose.ROTATE_270,
        180: Image.Transpose.ROTATE_180,
        270: Image.Transpose.ROTATE_90,
    }
    if rotations[orientation.rotation] is not None:
        image = image.transpose(rotations[orientation.rotation])
    if orientation.horizontal_mirror:
        image = image.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    if orientation.vertical_mirror:
        image = image.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
    return image
