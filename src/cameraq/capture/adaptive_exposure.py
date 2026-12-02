"""Per-mission exposure metering and tuning for Adaptive Exposure V1."""

from __future__ import annotations

import math
from pathlib import Path
from statistics import median

from PIL import Image

TARGET_LUMINANCE = 0.32
SMOOTHING = 0.30
DEADBAND_EV = 0.25
RESPONSE = 0.18
MAX_STEP_EV = 0.10
MIN_INTERVAL_SECONDS = 1.0
OVERHEAD_SECONDS = 0.9  # Pipeline warm-up, readout and JPEG I/O.
SENSOR_FRAMES_BUDGET = 4  # Allow for queued frames while controls settle.
FALLBACK_MIN_SECONDS = 0.0001
FALLBACK_MAX_SECONDS = 1.0
FALLBACK_SEED_SECONDS = 0.01


class AdaptiveExposure:
    def __init__(self, interval: float, camera_limits: tuple[float, float] | None):
        self.minimum, sensor_maximum = camera_limits or (
            FALLBACK_MIN_SECONDS, FALLBACK_MAX_SECONDS
        )
        cadence_maximum = (interval - OVERHEAD_SECONDS) / SENSOR_FRAMES_BUDGET
        self.maximum = math.floor(min(sensor_maximum, cadence_maximum) * 1e6) / 1e6
        if self.maximum < self.minimum:
            raise ValueError("Capture interval is too short for the camera's minimum exposure.")
        self.smoothed: float | None = None
        self.next_exposure = 0.0  # Let camera AE meter the first frame.

    def observe(self, image_path: Path, actual: float | None) -> dict:
        with Image.open(image_path) as image:
            image.draft("L", (80, 60))
            sample = image.convert("L").resize((80, 60), Image.Resampling.BOX)
            luminance = median(sample.getdata()) / 255

        self.smoothed = (
            luminance if self.smoothed is None
            else self.smoothed + SMOOTHING * (luminance - self.smoothed)
        )
        before = self.next_exposure
        seed = before or actual or FALLBACK_SEED_SECONDS
        error_ev = math.log2(TARGET_LUMINANCE / max(1 / 255, self.smoothed))
        step = 0.0
        if before and abs(error_ev) > DEADBAND_EV:
            step = math.copysign(
                min(MAX_STEP_EV, RESPONSE * (abs(error_ev) - DEADBAND_EV)),
                error_ev,
            )
        desired = seed * 2 ** step
        self.next_exposure = min(self.maximum, max(self.minimum, desired))
        return {
            "luminance": round(luminance, 6),
            "smoothed_luminance": round(self.smoothed, 6),
            "requested_exposure_seconds": before,
            "actual_exposure_seconds": actual,
            "next_exposure_seconds": self.next_exposure,
            "adjustment_ev": round(math.log2(self.next_exposure / seed), 6),
            "exposure_limit": (
                "minimum" if self.next_exposure == self.minimum
                else "maximum" if self.next_exposure == self.maximum
                else None
            ),
        }
