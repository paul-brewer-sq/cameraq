"""Per-mission exposure metering and tuning for both generations of adaptive exposure."""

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


def scene_statistics(image_path: Path) -> dict[str, float]:
    with Image.open(image_path) as image:
        image.draft("RGB", (80, 60))
        sample = image.convert("RGB").resize((80, 60), Image.Resampling.BOX)
    # A clipped red channel can precede clipping in sunset luminance.
    clipped = sum(max(pixel) >= 250 for pixel in sample.getdata())
    return {
        "luminance": round(median(sample.convert("L").getdata()) / 255, 6),
        "highlight_fraction": round(clipped / (sample.width * sample.height), 6),
    }


class AdaptiveExposure:
    def __init__(self, interval: float, camera_limits: tuple[float, float] | None,
                 target: float | None = None):
        self.minimum, sensor_maximum = camera_limits or (
            FALLBACK_MIN_SECONDS, FALLBACK_MAX_SECONDS
        )
        self.target = target
        self.filtered_highlights = None
        if target is not None:
            if camera_limits and not self.minimum <= target <= sensor_maximum:
                raise ValueError("Nighttime target is outside the reported sensor range.")
            self.maximum = target
        else:
            # Preserve V1 semantics for existing missions and legacy API opt-ins.
            cadence_maximum = (interval - OVERHEAD_SECONDS) / SENSOR_FRAMES_BUDGET
            self.maximum = math.floor(min(sensor_maximum, cadence_maximum) * 1e6) / 1e6
        if self.maximum < self.minimum:
            raise ValueError("Capture interval is too short for the camera's minimum exposure.")
        self.smoothed: float | None = None
        self.next_exposure = 0.0  # Let camera AE meter the first frame.
        self.previous_gain: float | None = None

    def observe(self, image_path: Path, actual: float | None,
                analogue_gain: float | None = None, digital_gain: float | None = None) -> dict:
        stats = scene_statistics(image_path)
        luminance = stats["luminance"]
        highlights = stats["highlight_fraction"]
        if self.filtered_highlights is None:
            self.filtered_highlights = highlights
        else:
            self.filtered_highlights += SMOOTHING * (highlights - self.filtered_highlights)
        self.smoothed = (
            luminance if self.smoothed is None
            else self.smoothed + SMOOTHING * (luminance - self.smoothed)
        )
        before = self.next_exposure
        seed = before or actual or FALLBACK_SEED_SECONDS
        # Express the measured light dose in equivalent shutter seconds at
        # the preceding gain. A stable gain (including a locked high ISO)
        # must not multiply the controller command on every frame.
        gain = math.prod(
            g if isinstance(g, (int, float)) and math.isfinite(g) and g > 0 else 1.0
            for g in (analogue_gain, digital_gain)
        )
        measured = actual * gain / (self.previous_gain or gain) if actual else seed
        self.previous_gain = gain
        feedback = measured if self.target is not None else seed
        # Gradually accept a darker rendering as shutter times lengthen.
        aim = TARGET_LUMINANCE
        if self.target is not None:
            night_weight = min(1.0, max(0.0, math.log2(feedback / 0.02) / 8))
            aim -= 0.21 * night_weight
        error_ev = math.log2(aim / max(1 / 255, self.smoothed))
        highlight_pressure = self.target is not None and self.filtered_highlights > 0.025
        if highlight_pressure:
            error_ev = min(error_ev, -math.log2(self.filtered_highlights / 0.025))
        step = 0.0
        if before and abs(error_ev) > DEADBAND_EV:
            step = math.copysign(
                min(MAX_STEP_EV, RESPONSE * (abs(error_ev) - DEADBAND_EV)),
                error_ev,
            )
        # Integrate a measured increment into the fractional command. Re-seeding
        # from a truncated shutter every frame can lose all sub-line progress.
        # Clip the command step even when the gain changes abruptly.
        desired = seed + min(seed, feedback) * (2 ** step - 1)
        self.next_exposure = min(self.maximum, max(self.minimum, desired))
        if not before:
            reason = "Native metering" if actual else "Meter unavailable, using seed"
        elif highlight_pressure and step < 0:
            reason = "Protecting highlights"
        elif self.next_exposure == self.maximum:
            reason = "At requested ceiling" if self.target else "V1 limit"
        elif self.next_exposure == self.minimum:
            reason = "Sensor minimum"
        else:
            reason = "Lengthening" if step > 0 else "Shortening" if step < 0 else "Holding"
        return {
            **stats,
            "controller_state": reason,
            "feedback_exposure_seconds": feedback,
            "target_reached": (actual >= 0.98 * self.target if self.target and actual else None),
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
