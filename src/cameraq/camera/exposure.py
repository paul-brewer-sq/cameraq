"""Exposure verification for a metered request, independent of JPEG handling."""

import math


class ImageStorageError(RuntimeError):
    """The acquired frame could not be written to storage."""


class ExposureControlError(RuntimeError):
    """Valid frames arrived but the requested controls did not settle."""


# Measured on the 4056 x 3040 IMX477 PiSP stream. See docs/exposure-response.md.
# V4L2 reports pixel rate, horizontal blanking, minimum coarse integration,
# and minimum vertical blanking. libcamera reserves 22 lines within each frame.
LINE_NS = (4056 + 19157) * (1e9 / 840_000_000)
MIN_LINES = 4
MAX_SHORT_LINES = 3040 + 48 - 22
SHORT_LIMIT_US = int(MAX_SHORT_LINES * LINE_NS / 1000)
MIN_FRAME_US = int((3040 + 48) * LINE_NS / 1000)


def short_exposures(target_us: int) -> tuple[int, int]:
    """Return ideal and round-tripped readings, in whole metadata microseconds."""
    lines = max(MIN_LINES, int(target_us * 1000 / LINE_NS))
    duration_ns = lines * LINE_NS
    # The Pi IPA converts duration back to unsigned lines after getBlanking.
    # Keep this second truncation: e.g. 12 lines can become 11. Accept the
    # ideal reading too, in case a newer pipeline avoids the second loss.
    applied_lines = int(duration_ns / LINE_NS)
    return int(duration_ns / 1000), int(applied_lines * LINE_NS / 1000)


def matches_exposure(target_us: int, actual_us: int, full_imx477: bool) -> bool:
    if not target_us:
        return True  # Native metering.
    if full_imx477 and target_us <= SHORT_LIMIT_US:
        return actual_us <= target_us and actual_us in short_exposures(target_us)
    if full_imx477 and target_us <= 15_000_000:
        # The frame limit follows the requested shutter. Allow its 22-line
        # integration margin, two conversions and one long-shift quantum.
        # Each shift doubles the quantum when the frame exceeds 16 bits.
        lines = math.ceil(target_us * 1000 / LINE_NS)
        quantum = 1 << max(0, lines.bit_length() - 16)
        budget = math.ceil((22 + 2 + quantum) * LINE_NS / 1000)
        return 0 <= target_us - actual_us <= min(budget, target_us * 0.02)
    # Beyond the measured range horizontal blanking can change too. Keep
    # the existing relative bound for uncharacterized modes and durations.
    tolerance = max(25, round(target_us * 0.02))
    return abs(actual_us - target_us) <= tolerance


def valid_exposure(value: object) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and value > 0
