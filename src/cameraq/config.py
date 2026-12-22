from __future__ import annotations

import json
import math
import os
import re
import tempfile
import threading
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, Mapping

from .errors import ConfigurationError


def _integer(value: Any, name: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigurationError(f"{name} must be an integer.")
    if not minimum <= value <= maximum:
        raise ConfigurationError(f"{name} must be between {minimum} and {maximum}.")
    return value


def _number(value: Any, name: str, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigurationError(f"{name} must be a number.")
    result = float(value)
    if not minimum <= result <= maximum:
        raise ConfigurationError(f"{name} must be between {minimum} and {maximum}.")
    return result


def _boolean(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigurationError(f"{name} must be true or false.")
    return value


def _mapping(value: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ConfigurationError(f"{name} must be an object.")
    return value


MAX_TIMELAPSE_FRAMES = 1_000_000
DEFAULT_OUTPUT_FRAME_RATE = 10


def validate_exposure_time_seconds(value: Any) -> float:
    """Validate the exposure shared by still and time-lapse capture."""
    result = _number(
        value,
        "exposure_time_seconds",
        -(1 << 60),
        86400,
    )
    if result < 0:
        raise ConfigurationError("Exposure Time must be zero or greater.")
    return result


def validate_capture_interval_seconds(value: Any) -> float:
    """Validate a capture interval independently of any exposure setting."""
    result = _number(
        value,
        "timelapse.interval_seconds",
        -(1 << 60),
        86400,
    )
    if result <= 0:
        raise ConfigurationError("Capture Interval must be greater than zero.")
    return result


def validate_timelapse_timing(
    interval_seconds: float,
    exposure_time_seconds: float,
) -> None:
    """Validate the relationship required only when starting a time-lapse."""
    if interval_seconds < exposure_time_seconds:
        raise ConfigurationError(
            "Timelapse Capture Interval must be greater than or equal to Exposure Time."
        )


def mission_duration_seconds(hours: Any, minutes: Any) -> int:
    """Validate UI duration components and return the requested capture window."""
    if isinstance(hours, bool) or not isinstance(hours, int) or hours < 0:
        raise ConfigurationError("Mission Duration Hours must be a whole number zero or greater.")
    if isinstance(minutes, bool) or not isinstance(minutes, int) or not 0 <= minutes <= 59:
        raise ConfigurationError("Mission Duration Minutes must be a whole number between 0 and 59.")
    duration = hours * 3600 + minutes * 60
    if duration <= 0:
        raise ConfigurationError("Mission Duration must be greater than zero.")
    return duration


def calculate_frame_count(
    duration_seconds: float,
    interval_seconds: float,
    exposure_time_seconds: float = 0.0,
) -> int:
    """Return an estimated number of capture opportunities inside a window.

    The estimate uses start-to-start cadence. A manual exposure is a known lower
    bound on the practical capture cycle, so the planning cadence is the greater
    of the requested interval and manual exposure. Automatic exposure and camera
    or storage overhead are not predictable here, making this an estimate rather
    than a capture target.
    """
    if duration_seconds <= 0:
        raise ConfigurationError("Mission Duration must be greater than zero.")
    if interval_seconds <= 0:
        raise ConfigurationError("Capture Interval must be greater than zero.")
    if exposure_time_seconds < 0:
        raise ConfigurationError("Exposure Time must be zero or greater.")
    planning_interval = max(interval_seconds, exposure_time_seconds)
    # Slots begin at elapsed zero and must be strictly before the stop boundary.
    # The small tolerance keeps exact multiples from gaining a boundary slot.
    frame_count = max(
        1, math.ceil((duration_seconds / planning_interval) - 1e-9)
    )
    if frame_count > MAX_TIMELAPSE_FRAMES:
        raise ConfigurationError(
            "Mission settings would capture more than 1,000,000 frames. "
            "Increase Capture Interval or shorten Mission Duration."
        )
    return frame_count


@dataclass(frozen=True)
class ImageConfig:
    width: int = 4056
    height: int = 3040
    format: str = "jpeg"
    jpeg_quality: int = 100

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ImageConfig:
        image_format = data.get("format", "jpeg")
        if not isinstance(image_format, str) or image_format.lower() != "jpeg":
            raise ConfigurationError("image.format must be jpeg in cameraQ v0.1.")
        return cls(
            width=_integer(data.get("width", 4056), "image.width", 64, 8192),
            height=_integer(data.get("height", 3040), "image.height", 64, 8192),
            format="jpeg",
            jpeg_quality=_integer(data.get("jpeg_quality", 100), "image.jpeg_quality", 1, 100),
        )


@dataclass(frozen=True)
class OrientationConfig:
    rotation: int = 0
    horizontal_mirror: bool = False
    vertical_mirror: bool = False

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> OrientationConfig:
        rotation = _integer(data.get("rotation", 0), "orientation.rotation", 0, 270)
        if rotation not in (0, 90, 180, 270):
            raise ConfigurationError("orientation.rotation must be 0, 90, 180, or 270.")
        return cls(
            rotation=rotation,
            horizontal_mirror=_boolean(
                data.get("horizontal_mirror", False), "orientation.horizontal_mirror"
            ),
            vertical_mirror=_boolean(data.get("vertical_mirror", False), "orientation.vertical_mirror"),
        )


@dataclass(frozen=True)
class TimelapseConfig:
    interval_seconds: float = 60.0
    duration_seconds: float = 3600.0
    exposure_time_seconds: float = 0.0
    output_frame_rate: int = DEFAULT_OUTPUT_FRAME_RATE
    exposure_mode: str | None = None  # Legacy numeric zero has no saved mode.
    lens_mm: int | None = None
    nighttime_target_seconds: float | None = None
    scheduled_start_at: str | None = None
    allow_skipped_slots: bool = False
    start_mode: str = "now"
    delay_hours: int = 0
    delay_minutes: int = 0
    time_of_day: str | None = None

    @property
    def duration_hours(self) -> int:
        return int(self.duration_seconds) // 3600

    @property
    def duration_minutes(self) -> int:
        return (int(self.duration_seconds) % 3600) // 60

    @property
    def frame_count(self) -> int:
        """Compatibility alias for the planning-only frame estimate."""
        return self.estimated_frames

    @property
    def estimated_frames(self) -> int:
        return calculate_frame_count(
            self.duration_seconds,
            self.interval_seconds,
            self.exposure_time_seconds,
        )

    @property
    def estimated_capture_cycle_seconds(self) -> float:
        return max(self.interval_seconds, self.exposure_time_seconds)

    @property
    def capture_span_seconds(self) -> float:
        return max(
            0.0,
            (self.estimated_frames - 1) * self.estimated_capture_cycle_seconds,
        )

    @property
    def estimated_video_duration_seconds(self) -> float:
        return self.estimated_frames / self.output_frame_rate

    def to_dict(self) -> dict[str, Any]:
        return {
            "exposure_mode": self.exposure_mode,
            "lens_mm": self.lens_mm,
            "nighttime_target_seconds": self.nighttime_target_seconds,
            "scheduled_start_at": self.scheduled_start_at,
            "start_mode": self.start_mode,
            "delay_hours": self.delay_hours,
            "delay_minutes": self.delay_minutes,
            "time_of_day": self.time_of_day,
            "allow_skipped_slots": self.allow_skipped_slots,
            "interval_seconds": self.interval_seconds,
            "duration_seconds": self.duration_seconds,
            "duration_hours": self.duration_hours,
            "duration_minutes": self.duration_minutes,
            "exposure_time_seconds": self.exposure_time_seconds,
            "output_frame_rate": self.output_frame_rate,
            "estimated_frames": self.estimated_frames,
            "estimated_capture_cycle_seconds": self.estimated_capture_cycle_seconds,
            "calculated_frame_count": self.estimated_frames,
            "capture_span_seconds": self.capture_span_seconds,
            "estimated_video_duration_seconds": round(
                self.estimated_video_duration_seconds, 3
            ),
            # Compatibility alias for schema-v2 configuration and API clients.
            "frame_count": self.estimated_frames,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> TimelapseConfig:
        interval_seconds = validate_capture_interval_seconds(
            data.get("interval_seconds", 60)
        )
        exposure_time_seconds = validate_exposure_time_seconds(
            data.get("exposure_time_seconds", 0)
        )
        if "duration_seconds" in data:
            duration_seconds = _number(
                data["duration_seconds"], "timelapse.duration_seconds", 0, 1 << 60
            )
            if duration_seconds <= 0:
                raise ConfigurationError("Mission Duration must be greater than zero.")
        elif "requested_duration_seconds" in data:
            duration_seconds = _number(
                data["requested_duration_seconds"],
                "timelapse.requested_duration_seconds",
                0,
                1 << 60,
            )
            if duration_seconds <= 0:
                raise ConfigurationError("Mission Duration must be greater than zero.")
        elif "duration_hours" in data or "duration_minutes" in data:
            duration_seconds = float(
                mission_duration_seconds(
                    data.get("duration_hours", 0), data.get("duration_minutes", 0)
                )
            )
        else:
            # Schema-v1/v2 compatibility: a legacy frame count represented one
            # capture interval of requested window per frame.
            legacy_frames = _integer(
                data.get("frame_count", 60),
                "timelapse.frame_count",
                1,
                MAX_TIMELAPSE_FRAMES,
            )
            duration_seconds = legacy_frames * interval_seconds

        output_frame_rate = _integer(
            data.get("output_frame_rate", DEFAULT_OUTPUT_FRAME_RATE),
            "timelapse.output_frame_rate",
            1,
            120,
        )
        mode = data.get("exposure_mode")
        if mode not in (None, "auto", "manual", "adaptive"):
            raise ConfigurationError("Select Auto, Manual, or Adaptive.")
        lens = data.get("lens_mm")
        if lens is not None and (type(lens) is not int or lens not in (6, 8, 12, 16, 25)):
            raise ConfigurationError("Choose a CameraQ lens.")
        target = data.get("nighttime_target_seconds")
        scheduled = data.get("scheduled_start_at")
        if scheduled is not None and not isinstance(scheduled, str):
            raise ConfigurationError("Scheduled start must be a local date and time.")
        start = data.get("start_mode", "absolute" if scheduled else "now")
        if start not in ("now", "delay", "time_of_day", "absolute"):
            raise ConfigurationError("Choose Now, Delay or Time of Day.")
        if bool(scheduled) != (start == "absolute"):
            raise ConfigurationError("An absolute timestamp cannot be combined with another start mode.")
        hours = _integer(data.get("delay_hours", 0), "Delay hours", 0, 9999)
        minutes = _integer(data.get("delay_minutes", 0), "Delay minutes", 0, 59)
        if (hours + minutes > 0) != (start == "delay"):
            raise ConfigurationError("Enter a positive delay only for Delay mode.")
        clock = data.get("time_of_day")
        if start == "time_of_day":
            if not isinstance(clock, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", clock):
                raise ConfigurationError("Enter a Raspberry Pi local time in HH:MM format.")
        elif clock is not None:
            raise ConfigurationError("Enter a clock time only for Time of Day.")
        if target is not None:
            target = validate_exposure_time_seconds(target)
        if mode is not None:
            if mode in ("manual", "adaptive") and lens is None:
                raise ConfigurationError("Select the installed lens.")
            if (mode == "manual") != (exposure_time_seconds > 0):
                raise ConfigurationError("Only Manual requires a positive fixed exposure.")
            if mode == "adaptive":
                if not target or interval_seconds < 1:
                    raise ConfigurationError("Adaptive requires a positive target and at least a 1 s interval.")
            elif target is not None:
                raise ConfigurationError("Only Adaptive uses a nighttime target.")
        result = cls(
            exposure_mode=mode,
            lens_mm=lens,
            nighttime_target_seconds=target,
            scheduled_start_at=scheduled or None,
            start_mode=start, delay_hours=hours, delay_minutes=minutes, time_of_day=clock,
            allow_skipped_slots=_boolean(data.get("allow_skipped_slots", False), "allow_skipped_slots"),
            interval_seconds=interval_seconds,
            duration_seconds=duration_seconds,
            exposure_time_seconds=exposure_time_seconds,
            output_frame_rate=output_frame_rate,
        )
        calculate_frame_count(
            result.duration_seconds,
            result.interval_seconds,
            result.exposure_time_seconds,
        )
        return result


@dataclass(frozen=True)
class PreviewConfig:
    width: int = 1280
    height: int = 720
    fps: int = 10

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> PreviewConfig:
        return cls(
            width=_integer(data.get("width", 1280), "preview.width", 160, 3840),
            height=_integer(data.get("height", 720), "preview.height", 120, 2160),
            fps=_integer(data.get("fps", 10), "preview.fps", 1, 30),
        )


@dataclass(frozen=True)
class ReliabilityConfig:
    """Bounded camera-operation and mission-watchdog policy."""

    capture_timeout_margin_seconds: float = 5.0
    minimum_capture_timeout_seconds: float = 10.0
    exposure_timeout_multiplier: float = 5.0
    watchdog_grace_seconds: float = 5.0
    watchdog_poll_seconds: float = 0.25
    camera_restart_delay_seconds: float = 1.0
    camera_restart_timeout_seconds: float = 20.0
    worker_termination_grace_seconds: float = 1.0
    max_recovery_attempts: int = 3

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ReliabilityConfig:
        return cls(
            capture_timeout_margin_seconds=_number(
                data.get("capture_timeout_margin_seconds", 5),
                "reliability.capture_timeout_margin_seconds",
                0,
                300,
            ),
            minimum_capture_timeout_seconds=_number(
                data.get("minimum_capture_timeout_seconds", 10),
                "reliability.minimum_capture_timeout_seconds",
                0.1,
                3600,
            ),
            exposure_timeout_multiplier=_number(
                data.get("exposure_timeout_multiplier", 5),
                "reliability.exposure_timeout_multiplier",
                1,
                20,
            ),
            watchdog_grace_seconds=_number(
                data.get("watchdog_grace_seconds", 5),
                "reliability.watchdog_grace_seconds",
                0,
                300,
            ),
            watchdog_poll_seconds=_number(
                data.get("watchdog_poll_seconds", 0.25),
                "reliability.watchdog_poll_seconds",
                0.01,
                60,
            ),
            camera_restart_delay_seconds=_number(
                data.get("camera_restart_delay_seconds", 1),
                "reliability.camera_restart_delay_seconds",
                0,
                60,
            ),
            camera_restart_timeout_seconds=_number(
                data.get("camera_restart_timeout_seconds", 20),
                "reliability.camera_restart_timeout_seconds",
                1,
                300,
            ),
            worker_termination_grace_seconds=_number(
                data.get("worker_termination_grace_seconds", 1),
                "reliability.worker_termination_grace_seconds",
                0,
                30,
            ),
            max_recovery_attempts=_integer(
                data.get("max_recovery_attempts", 3),
                "reliability.max_recovery_attempts",
                1,
                10,
            ),
        )


@dataclass(frozen=True)
class AppConfig:
    schema_version: int
    backend: str
    storage_path: str
    image: ImageConfig
    orientation: OrientationConfig
    timelapse: TimelapseConfig
    preview: PreviewConfig
    reliability: ReliabilityConfig
    low_storage_warning_threshold_bytes: int

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> AppConfig:
        backend = data.get("backend", "real")
        if backend not in ("real", "mock"):
            raise ConfigurationError("backend must be real or mock.")
        storage_path = data.get("storage_path", "data/missions")
        if not isinstance(storage_path, str) or not storage_path.strip():
            raise ConfigurationError("storage_path must be a non-empty string.")
        return cls(
            schema_version=_integer(data.get("schema_version", 1), "schema_version", 1, 1),
            backend=backend,
            storage_path=storage_path,
            image=ImageConfig.from_dict(_mapping(data.get("image", {}), "image")),
            orientation=OrientationConfig.from_dict(
                _mapping(data.get("orientation", {}), "orientation")
            ),
            timelapse=TimelapseConfig.from_dict(
                _mapping(data.get("timelapse", {}), "timelapse")
            ),
            preview=PreviewConfig.from_dict(_mapping(data.get("preview", {}), "preview")),
            reliability=ReliabilityConfig.from_dict(
                _mapping(data.get("reliability", {}), "reliability")
            ),
            low_storage_warning_threshold_bytes=_integer(
                data.get("low_storage_warning_threshold_bytes", 1073741824),
                "low_storage_warning_threshold_bytes",
                0,
                1 << 60,
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "backend": self.backend,
            "storage_path": self.storage_path,
            "image": asdict(self.image),
            "orientation": asdict(self.orientation),
            "timelapse": self.timelapse.to_dict(),
            "preview": asdict(self.preview),
            "reliability": asdict(self.reliability),
            "low_storage_warning_threshold_bytes": self.low_storage_warning_threshold_bytes,
        }


class ConfigService:
    def __init__(self, path: Path, project_root: Path) -> None:
        self.path = path.resolve()
        self.project_root = project_root.resolve()
        self._lock = threading.RLock()
        self._config = self._load()

    def _load(self) -> AppConfig:
        try:
            with self.path.open("r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError) as exc:
            raise ConfigurationError(f"Unable to load configuration {self.path}: {exc}") from exc
        return AppConfig.from_dict(_mapping(data, "configuration"))

    def get(self) -> AppConfig:
        with self._lock:
            return AppConfig.from_dict(self._config.to_dict())

    def resolved_storage_path(self, config: AppConfig | None = None) -> Path:
        selected = config or self.get()
        path = Path(selected.storage_path).expanduser()
        return (self.project_root / path).resolve() if not path.is_absolute() else path.resolve()

    def propose_image(self, values: Mapping[str, Any]) -> AppConfig:
        current = self.get()
        merged = asdict(current.image)
        merged.update(values)
        return replace(current, image=ImageConfig.from_dict(merged))

    def propose_orientation(self, values: Mapping[str, Any]) -> AppConfig:
        current = self.get()
        merged = asdict(current.orientation)
        merged.update(values)
        return replace(current, orientation=OrientationConfig.from_dict(merged))

    def propose_timelapse(self, values: Mapping[str, Any]) -> AppConfig:
        current = self.get()
        merged = current.timelapse.to_dict()
        numeric_only = "exposure_time_seconds" in values and "exposure_mode" not in values
        if numeric_only or "start_mode" in values or "scheduled_start_at" in values:
            # Replace the entire start choice, including when a legacy client clears it.
            for key in ("start_mode", "delay_hours", "delay_minutes", "time_of_day", "scheduled_start_at"):
                merged.pop(key, None)
        if numeric_only:
            # Numeric-only clients predate separate mode and schedule selection.
            merged.update(exposure_mode=None, nighttime_target_seconds=None,
                          scheduled_start_at=None, allow_skipped_slots=False)
        excluded = {"duration_hours", "duration_minutes", "frame_count"}
        if "duration_hours" in values or "duration_minutes" in values:
            merged["duration_seconds"] = mission_duration_seconds(
                values.get("duration_hours", current.timelapse.duration_hours),
                values.get("duration_minutes", current.timelapse.duration_minutes),
            )
            excluded.add("duration_seconds")
        elif "frame_count" in values and "duration_seconds" not in values:
            interval = values.get("interval_seconds", current.timelapse.interval_seconds)
            legacy_frames = _integer(
                values["frame_count"], "timelapse.frame_count", 1, MAX_TIMELAPSE_FRAMES
            )
            merged["duration_seconds"] = legacy_frames * float(interval)
        merged.update(
            {
                key: value
                for key, value in values.items()
                if key not in excluded
            }
        )
        return replace(current, timelapse=TimelapseConfig.from_dict(merged))

    def replace(self, config: AppConfig) -> None:
        validated = AppConfig.from_dict(config.to_dict())
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            descriptor, temporary = tempfile.mkstemp(
                prefix=f".{self.path.name}.", suffix=".tmp", dir=self.path.parent
            )
            try:
                with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                    json.dump(validated.to_dict(), handle, indent=2)
                    handle.write("\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary, self.path)
                self._config = validated
            except Exception:
                try:
                    os.unlink(temporary)
                except FileNotFoundError:
                    pass
                raise
