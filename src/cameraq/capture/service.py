from __future__ import annotations

import json
import math
import threading
import time
from dataclasses import asdict
from datetime import datetime, timedelta
from typing import Any, Callable

from cameraq.camera.service import CameraService
from cameraq.capture.adaptive_exposure import AdaptiveExposure, MIN_INTERVAL_SECONDS, scene_statistics
from cameraq.capture.preview_video import PreviewVideoService
from cameraq.capture.scheduling import capture_window, local_label
from cameraq.config import (
    ConfigService,
    TimelapseConfig,
    mission_duration_seconds,
    validate_exposure_time_seconds,
    validate_timelapse_timing,
)
from cameraq.errors import CameraQError, StateConflictError
from cameraq.storage import StorageService


class _CaptureCancelled(Exception):
    """Internal control flow for a stop requested during camera recovery."""


class _MissionDurationReached(Exception):
    """Internal control flow when no additional frame may begin."""


class CaptureService:
    ACTIVE_STATES = {"scheduled", "running", "recovering_camera", "stopping"}

    def __init__(
        self,
        camera: CameraService,
        storage: StorageService,
        config: ConfigService,
        logger: Any,
        *,
        now_provider: Callable[[], datetime] | None = None,
        monotonic_provider: Callable[[], float] | None = None,
        wait_provider: Callable[[threading.Event, float], bool] | None = None,
        scheduler_poll_seconds: float = 0.25,
        ffmpeg_locator: Callable[[str], str | None] | None = None,
        preview_process_factory: Callable[..., Any] | None = None,
    ) -> None:
        self._camera = camera
        self._storage = storage
        self._config = config
        self._logger = logger
        self._now_provider = now_provider or (lambda: datetime.now().astimezone())
        self._monotonic = monotonic_provider or time.monotonic
        self._wait_provider = wait_provider or (
            lambda event, timeout: event.wait(timeout)
        )
        self._scheduler_poll_seconds = scheduler_poll_seconds
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._schedule_wake = threading.Event()
        self._shutdown_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._started_monotonic: float | None = None
        self._ended_monotonic: float | None = None
        self._stop_deadline_monotonic: float | None = None
        self._slot_origin_monotonic: float | None = None
        self._capture_started_monotonic: float | None = None
        self._capture_deadline_monotonic: float | None = None
        self._progress_deadline_monotonic: float | None = None
        self._watchdog_abort_issued = False
        self._watchdog_triggered_at: str | None = None
        self._watchdog_failure_pending = False
        self._last_capture_failure_was_timeout = False
        self._status = self._idle_status()
        self._preview_video = PreviewVideoService(
            storage,
            logger,
            update_callback=self._preview_video_updated,
            ffmpeg_locator=ffmpeg_locator,
            process_factory=preview_process_factory,
            initially_held=True,
        )
        self._scheduled_video_hold = False
        self._restore_persisted_mission()
        self._preview_video.resume_after_capture()
        self._watchdog_thread = threading.Thread(
            target=self._watchdog_loop,
            name="cameraq-mission-watchdog",
            daemon=True,
        )
        self._watchdog_thread.start()

    @staticmethod
    def _idle_status() -> dict[str, Any]:
        return {
            "state": "not_started",
            "mission_id": None,
            "frames_captured": 0,
            "captured_frames": 0,
            "total_frames": 0,
            "estimated_frames": 0,
            "skipped_capture_slots": 0,
            "interval_seconds": None,
            "exposure_time_seconds": None,
            "exposure_changes": [],
            "adaptive_exposure": False,
            "actual_exposure_seconds": None,
            "requested_duration_seconds": None,
            "requested_duration_hours": None,
            "requested_duration_minutes": None,
            "capture_span_seconds": None,
            "output_frame_rate": None,
            "estimated_video_duration_seconds": None,
            "scheduled_start_at": None,
            "started_at": None,
            "actual_start_at": None,
            "stop_at": None,
            "actual_completed_at": None,
            "completion_reason": None,
            "completed_early": False,
            "user_stopped": False,
            "stop_requested_at": None,
            "actual_duration_seconds": None,
            "last_frame_at": None,
            "estimated_completion_at": None,
            "destination": None,
            "error": None,
            "frame_capture_completed": False,
            "preview_video_state": "not_applicable",
            "preview_video_filename": None,
            "preview_video_path": None,
            "preview_video_error": None,
            "capture_failures": [],
            "consecutive_capture_failures": 0,
            "recovery_attempt_count": 0,
            "recovery_started_at": None,
            "recovery_completed_at": None,
            "last_successful_frame_at": None,
            "last_successful_frame_number": None,
            "failure_code": None,
            "failure_message": None,
            "partial_preview": False,
            "recovery_message": None,
            "watchdog_triggered_at": None,
            "next_capture_slot_index": 0,
        }

    def _now(self) -> datetime:
        selected = self._now_provider()
        if selected.tzinfo is None:
            return selected.astimezone()
        return selected.astimezone()

    def _now_iso(self) -> str:
        return self._now().isoformat(timespec="seconds")

    @staticmethod
    def _timing_iso(value: datetime) -> str:
        """Preserve sub-second mission boundaries for short and scaled runs."""
        return value.isoformat(timespec="microseconds")

    @staticmethod
    def _parse_persisted_timestamp(
        value: Any,
        field_name: str,
        *,
        allow_legacy_naive: bool = True,
    ) -> datetime:
        if not isinstance(value, str) or not value.strip():
            raise CameraQError(
                "invalid_mission_timing",
                f"Mission {field_name} is missing or invalid.",
                500,
            )
        try:
            selected = datetime.fromisoformat(value.strip())
        except ValueError as exc:
            raise CameraQError(
                "invalid_mission_timing",
                f"Mission {field_name} is not a valid ISO 8601 timestamp.",
                500,
            ) from exc
        if selected.tzinfo is None:
            if not allow_legacy_naive:
                raise CameraQError(
                    "invalid_mission_timing",
                    f"Mission {field_name} must include a UTC offset.",
                    500,
                )
            # Legacy metadata used appliance-local naive timestamps.
            selected = selected.astimezone()
        return selected.astimezone()

    def _mission_stop_at(
        self,
        mission: dict[str, Any],
        settings: TimelapseConfig,
    ) -> tuple[datetime, bool]:
        persisted = mission.get("stop_at")
        if persisted:
            return self._parse_persisted_timestamp(persisted, "stop_at"), False

        duration_value = mission.get("requested_duration_seconds")
        if not isinstance(duration_value, (int, float)) or duration_value <= 0:
            duration_value = settings.duration_seconds
        boundary_value = (
            mission.get("scheduled_start_at")
            if mission.get("scheduled_start_at")
            else mission.get("actual_start_at") or mission.get("started_at")
        )
        boundary = self._parse_persisted_timestamp(
            boundary_value,
            "scheduled_start_at"
            if mission.get("scheduled_start_at")
            else "actual_start_at",
        )
        return boundary + timedelta(seconds=float(duration_value)), True

    def _configure_runtime_timing(
        self,
        *,
        actual_start: datetime,
        stop_at: datetime,
        slot_origin: datetime,
    ) -> None:
        now = self._now()
        monotonic_now = self._monotonic()
        self._started_monotonic = monotonic_now - max(
            0.0, (now - actual_start).total_seconds()
        )
        self._stop_deadline_monotonic = monotonic_now + max(
            0.0, (stop_at - now).total_seconds()
        )
        self._slot_origin_monotonic = monotonic_now - max(
            0.0, (now - slot_origin).total_seconds()
        )

    @staticmethod
    def _actual_duration_seconds(
        actual_start: datetime | None,
        completed_at: datetime,
    ) -> float | None:
        if actual_start is None:
            return None
        return round(max(0.0, (completed_at - actual_start).total_seconds()), 3)

    def _ensure_frame_may_start_locked(
        self,
        exposure_time_seconds: float,
    ) -> None:
        if self._stop_event.is_set() or self._status.get("state") == "stopping":
            raise _CaptureCancelled()
        if self._status.get("state") not in {"running", "recovering_camera"}:
            raise _CaptureCancelled()
        mission = self._storage.active()
        if (
            mission is None
            or mission.get("mission_id") != self._status.get("mission_id")
        ):
            raise _CaptureCancelled()
        stop_at = self._parse_persisted_timestamp(
            mission.get("stop_at") or self._status.get("stop_at"),
            "stop_at",
            allow_legacy_naive=False,
        )
        now = self._now()
        monotonic_now = self._monotonic()
        deadline = self._stop_deadline_monotonic
        if now >= stop_at or (
            deadline is not None and monotonic_now >= deadline
        ):
            raise _MissionDurationReached()
        if exposure_time_seconds > 0 and (
            now + timedelta(seconds=exposure_time_seconds) > stop_at
            or (
                deadline is not None
                and monotonic_now + exposure_time_seconds > deadline
            )
        ):
            raise _MissionDurationReached()

    @staticmethod
    def _format_local_event_time(value: datetime) -> str:
        local = value.astimezone()
        hour = local.strftime("%I").lstrip("0") or "0"
        timezone_name = local.tzname() or "local time"
        return (
            f"{local:%B} {local.day}, {local.year} at "
            f"{hour}:{local:%M:%S} {local:%p} {timezone_name}"
        )

    @staticmethod
    def _settings_status(settings: TimelapseConfig) -> dict[str, Any]:
        return {
            "exposure_mode": settings.exposure_mode,
            "lens_mm": settings.lens_mm,
            "allow_skipped_slots": settings.allow_skipped_slots,
            "nighttime_target_seconds": settings.nighttime_target_seconds,
            "total_frames": settings.estimated_frames,
            "estimated_frames": settings.estimated_frames,
            "interval_seconds": settings.interval_seconds,
            "exposure_time_seconds": settings.exposure_time_seconds,
            "requested_duration_seconds": settings.duration_seconds,
            "requested_duration_hours": settings.duration_hours,
            "requested_duration_minutes": settings.duration_minutes,
            "capture_span_seconds": settings.capture_span_seconds,
            "output_frame_rate": settings.output_frame_rate,
            "estimated_video_duration_seconds": round(
                settings.estimated_video_duration_seconds, 3
            ),
        }

    def _capture_timeout_seconds(self, exposure_time_seconds: float) -> float:
        policy = self._config.get().reliability
        native_budget = max(
            policy.minimum_capture_timeout_seconds,
            exposure_time_seconds * policy.exposure_timeout_multiplier,
        )
        return native_budget + policy.capture_timeout_margin_seconds

    @staticmethod
    def _failure_code(exc: Exception) -> str:
        if isinstance(exc, CameraQError):
            return exc.code
        if isinstance(exc, TimeoutError):
            return "camera_capture_timeout"
        if isinstance(exc, OSError):
            # CameraService wraps device errors. Local filesystem operations
            # (e.g. the atomic image commit) can fail independently.
            return "storage_write_failed"
        return "capture_failed"

    @classmethod
    def _can_reopen_for(cls, exc: Exception) -> bool:
        return cls._failure_code(exc) in {
            "camera_capture_timeout", "mission_watchdog_timeout", "capture_failed", "camera_unavailable",
        }

    @classmethod
    def _is_timeout_failure(cls, exc: Exception) -> bool:
        code = cls._failure_code(exc)
        return code in {"camera_capture_timeout", "mission_watchdog_timeout"}

    def _set_expected_progress_deadline(
        self,
        scheduled_capture_monotonic: float,
        capture_timeout_seconds: float,
    ) -> None:
        grace = self._config.get().reliability.watchdog_grace_seconds
        with self._lock:
            self._progress_deadline_monotonic = (
                max(scheduled_capture_monotonic, self._monotonic())
                + capture_timeout_seconds
                + grace
            )
            self._watchdog_abort_issued = False

    def _capture_operation_started(self, timeout_seconds: float) -> None:
        started = self._monotonic()
        with self._lock:
            self._capture_started_monotonic = started
            self._capture_deadline_monotonic = started + timeout_seconds
            # A reopened camera can take most of the capture budget on its
            # first long exposure. The restart deadline no longer applies.
            self._progress_deadline_monotonic = (
                self._capture_deadline_monotonic + self._config.get().reliability.watchdog_grace_seconds
            )
            self._watchdog_abort_issued = False

    def _capture_operation_finished(self) -> None:
        with self._lock:
            self._capture_started_monotonic = None
            self._capture_deadline_monotonic = None
            self._watchdog_abort_issued = False

    def _watchdog_loop(self) -> None:
        while not self._shutdown_event.is_set():
            policy = self._config.get().reliability
            if self._shutdown_event.wait(policy.watchdog_poll_seconds):
                return
            now = self._monotonic()
            reason: str | None = None
            with self._lock:
                active = self._status.get("state") in {
                    "running",
                    "recovering_camera",
                    "stopping",
                }
                if not active or self._watchdog_abort_issued:
                    continue
                if (
                    self._capture_deadline_monotonic is not None
                    and now > self._capture_deadline_monotonic
                ):
                    reason = "capture operation exceeded its allowed duration"
                elif (
                    self._progress_deadline_monotonic is not None
                    and now > self._progress_deadline_monotonic
                ):
                    reason = "camera worker made no successful frame progress"
                if reason is None:
                    continue
                self._watchdog_abort_issued = True
                self._watchdog_triggered_at = self._now_iso()
                self._watchdog_failure_pending = True
                self._status["watchdog_triggered_at"] = self._watchdog_triggered_at
                self._status["recovery_message"] = "Camera timeout detected"
            aborted = self._camera.abort_timed_out_operation()
            self._logger.error(
                "Mission watchdog fired: reason=%s worker_terminated=%s mission=%s.",
                reason,
                aborted,
                self._status.get("mission_id"),
            )

    def _status_from_mission(
        self,
        mission: dict[str, Any],
        settings: TimelapseConfig,
        *,
        state: str,
        stop_at: datetime | None,
    ) -> dict[str, Any]:
        frames = int(
            mission.get("captured_frames", mission.get("frames_captured", 0)) or 0
        )
        result = self._idle_status()
        result.update(
            state=state,
            adaptive_exposure=bool(mission.get("adaptive_exposure")),
            mission_id=mission.get("mission_id"),
            frames_captured=frames,
            captured_frames=frames,
            skipped_capture_slots=int(
                mission.get("skipped_capture_slots", 0) or 0
            ),
            scheduled_start_at=mission.get("scheduled_start_at"),
            started_at=mission.get("actual_start_at") or mission.get("started_at"),
            actual_start_at=mission.get("actual_start_at")
            or mission.get("started_at"),
            stop_at=(
                self._timing_iso(stop_at)
                if stop_at is not None
                else mission.get("stop_at")
            ),
            actual_completed_at=mission.get("actual_completed_at")
            or mission.get("capture_ended_at"),
            completion_reason=mission.get("completion_reason"),
            completed_early=bool(mission.get("completed_early")),
            user_stopped=bool(mission.get("user_stopped")),
            stop_requested_at=mission.get("stop_requested_at")
            or mission.get("cancellation_requested_at"),
            actual_duration_seconds=mission.get("actual_duration_seconds"),
            last_frame_at=mission.get("last_frame_at"),
            estimated_completion_at=(
                self._timing_iso(stop_at)
                if stop_at is not None
                and state in {"running", "recovering_camera", "stopping"}
                else None
            ),
            destination=mission.get("storage_path"),
            error=mission.get("failure_message"),
            frame_capture_completed=bool(
                mission.get("frame_capture_completed", False)
            ),
            preview_video_state=mission.get(
                "preview_video_state", "awaiting_capture"
            ),
            preview_video_filename=mission.get("preview_video_filename"),
            preview_video_path=mission.get("preview_video_path"),
            preview_video_error=mission.get("preview_video_error"),
            capture_failures=list(mission.get("capture_failures", [])),
            consecutive_capture_failures=mission.get(
                "consecutive_capture_failures", 0
            ),
            recovery_attempt_count=mission.get("recovery_attempt_count", 0),
            recovery_started_at=mission.get("recovery_started_at"),
            recovery_completed_at=mission.get("recovery_completed_at"),
            last_successful_frame_at=mission.get("last_successful_frame_at"),
            last_successful_frame_number=mission.get(
                "last_successful_frame_number"
            ),
            failure_code=mission.get("failure_code"),
            failure_message=mission.get("failure_message"),
            partial_preview=bool(mission.get("partial_preview")),
            recovery_message=mission.get("recovery_message"),
            watchdog_triggered_at=mission.get("watchdog_triggered_at"),
            exposure_changes=list(mission.get("exposure_changes", [])),
            next_capture_slot_index=int(
                mission.get(
                    "next_capture_slot_index",
                    frames + int(mission.get("skipped_capture_slots", 0) or 0),
                )
                or 0
            ),
        )
        result.update(self._settings_status(settings))
        return result

    def _restore_persisted_mission(self) -> None:
        mission = self._storage.active()
        if mission is None or mission.get("mission_type") != "timelapse":
            return
        stored_settings = mission.get("capture_settings") or {}
        try:
            settings = (
                TimelapseConfig.from_dict(stored_settings)
                if stored_settings
                else self._config.get().timelapse
            )
        except Exception as exc:
            ended = self._now()
            self._storage.record_error(str(exc))
            self._storage.update_active(
                status="failed",
                ended_at=self._timing_iso(ended),
                actual_completed_at=self._timing_iso(ended),
                completion_reason="capture_error",
                failure_code="invalid_mission_timing",
                failure_message=str(exc),
            )
            self._logger.exception(
                "Persisted time-lapse settings could not be restored: %s",
                mission.get("mission_id"),
            )
            return

        status = str(mission.get("status"))
        if status == "generating_preview":
            self._status = self._status_from_mission(
                mission, settings, state="generating_preview", stop_at=None
            )
            return
        if status == "completed" and mission.get("frame_capture_completed") is True:
            # Completed legacy missions are displayed as written, not reinterpreted.
            self._status = self._status_from_mission(
                mission, settings, state="completed", stop_at=None
            )
            return
        if status not in {"scheduled", "running", "recovering_camera", "stopping"}:
            return

        try:
            stop_at, derived = self._mission_stop_at(mission, settings)
            if derived:
                mission = self._storage.update_active(
                    stop_at=self._timing_iso(stop_at),
                    requested_duration_seconds=settings.duration_seconds,
                    estimated_frames=settings.estimated_frames,
                    expected_frame_estimate=settings.estimated_frames,
                )
            if status == "scheduled":
                scheduled = self._parse_persisted_timestamp(
                    mission.get("scheduled_start_at"), "scheduled_start_at"
                )
                self._status = self._status_from_mission(
                    mission, settings, state="scheduled", stop_at=stop_at
                )
                if self._now() >= stop_at:
                    self._finalize_capture_phase(
                        terminal_state="completed",
                        completion_reason="scheduled_window_expired",
                        settings=settings,
                    )
                    return
                self._start_scheduler_thread(settings, scheduled)
                self._logger.info(
                    "Scheduled time-lapse restored: %s (start=%s local time, stop=%s).",
                    mission.get("mission_id"),
                    scheduled.strftime("%Y-%m-%d %H:%M:%S"),
                    self._timing_iso(stop_at),
                )
                return

            actual_start = self._parse_persisted_timestamp(
                mission.get("actual_start_at") or mission.get("started_at"),
                "actual_start_at",
            )
            self._status = self._status_from_mission(
                mission,
                settings,
                state="stopping" if status == "stopping" else "running",
                stop_at=stop_at,
            )
            if status == "stopping":
                stopped_by_user = bool(
                    mission.get("user_stopped")
                    or mission.get("stop_requested_at")
                    or mission.get("cancellation_requested_at")
                    or mission.get("completion_reason") == "user_stopped"
                )
                self._finalize_capture_phase(
                    terminal_state="completed" if stopped_by_user else "cancelled",
                    completion_reason=(
                        "user_stopped" if stopped_by_user else "user_cancelled"
                    ),
                    settings=settings,
                )
                return
            if self._now() >= stop_at:
                self._finalize_capture_phase(
                    terminal_state="completed",
                    completion_reason="scheduled_duration_reached",
                    settings=settings,
                )
                return
            slot_origin = (
                self._parse_persisted_timestamp(
                    mission.get("scheduled_start_at"), "scheduled_start_at"
                )
                if mission.get("scheduled_start_at")
                else actual_start
            )
            self._stop_event.clear()
            if not self._begin_running_locked(
                settings,
                actual_start=actual_start,
                stop_at=stop_at,
                slot_origin=slot_origin,
                restoring=True,
            ):
                return
            self._thread = threading.Thread(
                target=self._run_timelapse,
                args=(settings,),
                kwargs={"restoring": True},
                name="cameraq-timelapse-recovery",
                daemon=True,
            )
            self._thread.start()
            self._logger.info(
                "Running time-lapse recovered: %s (stop=%s).",
                mission.get("mission_id"),
                self._timing_iso(stop_at),
            )
        except Exception as exc:
            self._logger.exception(
                "Persisted time-lapse could not be recovered: %s",
                mission.get("mission_id"),
            )
            self._status = self._status_from_mission(
                self._storage.active() or mission,
                settings,
                state="failed",
                stop_at=None,
            )
            self._finalize_capture_phase(
                terminal_state="failed",
                completion_reason="capture_error",
                settings=settings,
                failure_code="mission_recovery_failed",
                failure_message=str(exc),
            )

    def library_catalog(self) -> dict:
        return self._storage.library.catalog()

    def delete_library_mission(self, mission_id: str) -> dict[str, Any]:
        # Capture finalization marks the preview queued under this same lock
        # before the encoder starts work. Its terminal update releases the hold.
        with self._lock:
            return self._storage.delete_mission(mission_id)

    def create_mission(self, name: str | None) -> dict[str, Any]:
        with self._lock:
            if self._status["state"] in self.ACTIVE_STATES:
                raise StateConflictError(
                    "timelapse_active", "A new mission cannot be created while a time-lapse is active."
                )
            mission = self._create_mission(name, mission_type="manual")
            if self._status["state"] in {"completed", "cancelled", "failed"}:
                self._status = self._idle_status()
                self._started_monotonic = None
                self._ended_monotonic = None
                self._stop_deadline_monotonic = None
                self._slot_origin_monotonic = None
            return mission

    def _create_mission(
        self,
        name: str | None,
        *,
        mission_type: str,
        timelapse_settings: TimelapseConfig | None = None,
    ) -> dict[str, Any]:
        config = self._config.get()
        camera = self._camera.status()
        return self._storage.create_mission(
            name,
            mission_type=mission_type,
            camera={
                "model": camera.get("model"),
                "backend": camera.get("backend"),
                "mode": camera.get("mode"),
                "resolution": camera.get("configured_resolution"),
            },
            image_settings=asdict(config.image),
            orientation=asdict(config.orientation),
            capture_settings=(timelapse_settings or config.timelapse).to_dict(),
        )

    def capture_still(
        self,
        mission_name: str | None = None,
        exposure_time_seconds: Any = None,
    ) -> dict[str, Any]:
        with self._lock:
            if self._status["state"] in self.ACTIVE_STATES:
                raise StateConflictError(
                    "timelapse_active", "A still cannot be captured while a time-lapse is active."
                )
            configured_capture = self._config.get().timelapse
            selected_exposure = validate_exposure_time_seconds(
                configured_capture.exposure_time_seconds
                if exposure_time_seconds is None
                else exposure_time_seconds
            )
            still_capture_settings = configured_capture.to_dict()
            still_capture_settings.update(
                exposure_time_seconds=selected_exposure,
                exposure_mode="manual" if selected_exposure else "auto",
                nighttime_target_seconds=None, scheduled_start_at=None, allow_skipped_slots=False,
                start_mode="now", delay_hours=0, delay_minutes=0, time_of_day=None,
            )
            mission = self._create_mission(
                mission_name if mission_name is not None else "still-capture",
                mission_type="still",
            )
            started_at = self._now_iso()
            started_monotonic = self._monotonic()
            self._storage.update_active(
                status="running",
                started_at=started_at,
                capture_settings=still_capture_settings,
            )
            self._logger.info(
                "Still capture mission started: %s (path=%s, exposure_seconds=%.3f)",
                mission["mission_id"],
                mission["storage_path"],
                selected_exposure,
            )
            try:
                self._preview_video.suspend_for_capture()
                try:
                    result = self._capture_frame(
                        timelapse=False,
                        exposure_time_seconds=selected_exposure,
                    )
                finally:
                    self._preview_video.resume_after_capture()
            except Exception as exc:
                ended_at = self._now_iso()
                actual_duration = round(max(0.0, self._monotonic() - started_monotonic), 3)
                failure_code = self._failure_code(exc)
                self._storage.update_active(
                    status="failed",
                    ended_at=ended_at,
                    capture_ended_at=ended_at,
                    failure_at=ended_at,
                    actual_duration_seconds=actual_duration,
                    completed_frame_count=0,
                    expected_frame_estimate=1,
                    failure_code=failure_code,
                    failure_message=str(exc),
                )
                self._logger.exception("Still capture mission failed: %s", mission["mission_id"])
                raise

            actual_duration = round(max(0.0, self._monotonic() - started_monotonic), 3)
            self._storage.update_active(
                status="completed",
                ended_at=result["captured_at"],
                actual_duration_seconds=actual_duration,
                frame_capture_completed=True,
                frame_capture_completed_at=result["captured_at"],
                capture_ended_at=result["captured_at"],
                completed_frame_count=1,
                expected_frame_estimate=1,
            )
            self._logger.info(
                "Still capture mission completed: %s (image=%s)",
                mission["mission_id"],
                result["path"],
            )
            result["mission_id"] = mission["mission_id"]
            result["mission_path"] = mission["storage_path"]
            result["exposure_time_seconds"] = selected_exposure
            return result

    def _reserve_retry_slot(
        self, settings: TimelapseConfig, exposure: float, timeout: float,
    ) -> int:
        """After timeout, resume on the original grid without a catch-up burst."""
        with self._lock:
            self._ensure_frame_may_start_locked(exposure)
            self._skip_missed_slots_locked(settings)
            slot = self._status["next_capture_slot_index"]
            target = self._slot_origin_monotonic + slot * settings.interval_seconds
            if target >= self._stop_deadline_monotonic or target + exposure > self._stop_deadline_monotonic:
                raise _MissionDurationReached()
            self._set_expected_progress_deadline(target, timeout)
        if self._wait_provider(self._stop_event, max(0, target - self._monotonic())):
            raise _CaptureCancelled()
        with self._lock:
            self._ensure_frame_may_start_locked(exposure)
            self._status["next_capture_slot_index"] = slot + 1
            self._storage.update_active(next_capture_slot_index=slot + 1)
        return slot

    def _capture_frame(
        self,
        *,
        timelapse: bool,
        exposure_time_seconds: float = 0.0,
        ceiling: float | None = None,
        settings: TimelapseConfig | None = None,
    ) -> dict[str, Any]:
        timeout_seconds = self._capture_timeout_seconds(exposure_time_seconds)
        policy = self._config.get().reliability
        last_error: Exception | None = None

        try:
            if timelapse:
                with self._lock:
                    self._ensure_frame_may_start_locked(exposure_time_seconds)
            return self._capture_frame_once(
                timelapse=timelapse,
                exposure_time_seconds=exposure_time_seconds,
                timeout_seconds=timeout_seconds,
                ceiling=ceiling,
            )
        except (_CaptureCancelled, _MissionDurationReached):
            raise
        except Exception as exc:
            last_error = exc
            self._record_capture_failure(
                exc,
                timeout_seconds=timeout_seconds,
                capture_attempt=1,
                recovery_attempt=None,
            )
            if not self._can_reopen_for(exc):
                raise

        retry_slot = None
        for recovery_attempt in range(1, policy.max_recovery_attempts + 1):
            if timelapse:
                with self._lock:
                    self._ensure_frame_may_start_locked(exposure_time_seconds)
            recovery_started_at = self._now_iso()
            current = self._storage.active() or {}
            total_attempts = int(current.get("recovery_attempt_count", 0)) + 1
            first_recovery_started = (
                current.get("recovery_started_at") or recovery_started_at
            )
            self._storage.update_active(
                status="recovering_camera",
                recovery_attempt_count=total_attempts,
                recovery_started_at=first_recovery_started,
            )
            self._camera.mark_recovering()
            with self._lock:
                self._progress_deadline_monotonic = (
                    self._monotonic()
                    + policy.camera_restart_delay_seconds
                    + policy.camera_restart_timeout_seconds
                    + policy.watchdog_grace_seconds
                )
                self._watchdog_abort_issued = False
                if timelapse:
                    self._status.update(
                        state="recovering_camera",
                        recovery_attempt_count=total_attempts,
                        recovery_started_at=first_recovery_started,
                        recovery_message=(
                            "Recovering camera — attempt "
                            f"{recovery_attempt} of {policy.max_recovery_attempts}"
                        ),
                    )
            self._logger.warning(
                "Camera capture failure; recovery starting: mission=%s attempt=%s/%s "
                "failure_code=%s error=%s",
                current.get("mission_id"),
                recovery_attempt,
                policy.max_recovery_attempts,
                self._failure_code(last_error or RuntimeError("unknown failure")),
                last_error,
            )

            if timelapse:
                if self._wait_provider(
                    self._stop_event, policy.camera_restart_delay_seconds
                ):
                    raise _CaptureCancelled()
            elif policy.camera_restart_delay_seconds:
                time.sleep(policy.camera_restart_delay_seconds)

            detail = {
                "attempt": recovery_attempt,
                "started_at": recovery_started_at,
                "completed_at": None,
                "camera_reinitialized": False,
                "retry_succeeded": False,
                "error": None,
            }
            try:
                self._camera.recover_camera(exposure_time_seconds)
                detail["camera_reinitialized"] = True
                self._logger.info(
                    "Camera reopened for %s, attempt %s, shutter %.6f s, capture budget %.3f s.",
                    current.get("mission_id"), recovery_attempt, exposure_time_seconds, timeout_seconds,
                )
            except Exception as exc:
                last_error = exc
                detail["completed_at"] = self._now_iso()
                detail["error"] = str(exc)
                self._append_recovery_detail(detail)
                self._logger.exception(
                    "Camera recovery initialization failed: mission=%s attempt=%s/%s",
                    current.get("mission_id"),
                    recovery_attempt,
                    policy.max_recovery_attempts,
                )
                continue

            if timelapse:
                try:
                    if self._last_capture_failure_was_timeout and settings is not None:
                        retry_slot = self._reserve_retry_slot(settings, exposure_time_seconds, timeout_seconds)
                        detail["retry_slot"] = retry_slot
                    with self._lock:
                        self._ensure_frame_may_start_locked(
                            exposure_time_seconds
                        )
                except (_CaptureCancelled, _MissionDurationReached) as exc:
                    detail["completed_at"] = self._now_iso()
                    detail["error"] = (
                        "Capture window ended during camera recovery."
                        if isinstance(exc, _MissionDurationReached)
                        else "Capture was cancelled after camera reinitialization."
                    )
                    self._append_recovery_detail(detail)
                    raise

            try:
                result = self._capture_frame_once(
                    timelapse=timelapse,
                    exposure_time_seconds=exposure_time_seconds,
                    timeout_seconds=timeout_seconds,
                    ceiling=ceiling,
                )
            except (_CaptureCancelled, _MissionDurationReached):
                raise
            except Exception as exc:
                last_error = exc
                detail["completed_at"] = self._now_iso()
                detail["error"] = str(exc)
                self._append_recovery_detail(detail)
                self._record_capture_failure(
                    exc,
                    timeout_seconds=timeout_seconds,
                    capture_attempt=recovery_attempt + 1,
                    recovery_attempt=recovery_attempt,
                )
                if not self._can_reopen_for(exc):
                    raise
                continue

            recovered_at = self._now_iso()
            if retry_slot is not None:
                result["retry_slot"] = retry_slot
            detail["completed_at"] = recovered_at
            detail["retry_succeeded"] = True
            self._append_recovery_detail(detail)
            self._storage.update_active(
                status="running",
                consecutive_capture_failures=0,
                recovery_completed_at=recovered_at,
            )
            with self._lock:
                if timelapse:
                    self._status.update(
                        state="running",
                        consecutive_capture_failures=0,
                        recovery_completed_at=recovered_at,
                        recovery_message="Camera recovered; capture continuing",
                    )
            recovery_kind = (
                "timeout"
                if self._last_capture_failure_was_timeout
                else "failure"
            )
            self._logger.info(
                "Camera recovered after %s. Mission=%s recovery_attempt=%s.",
                recovery_kind,
                current.get("mission_id"),
                recovery_attempt,
            )
            return result

        reason = (
            "Mission ended after camera recovery failed: "
            f"{policy.max_recovery_attempts} recovery attempts were exhausted. "
            f"Last error: {last_error}"
        )
        raise CameraQError("camera_recovery_exhausted", reason, 500) from last_error

    def _capture_frame_once(
        self,
        *,
        timelapse: bool,
        exposure_time_seconds: float,
        timeout_seconds: float,
        ceiling: float | None,
    ) -> dict[str, Any]:
        if timelapse:
            with self._lock:
                self._ensure_frame_may_start_locked(exposure_time_seconds)
        temporary, final_path, sequence = self._storage.allocate_image()
        if timelapse:
            try:
                with self._lock:
                    # This is the final synchronized decision immediately before
                    # invoking the camera capture operation.
                    self._ensure_frame_may_start_locked(exposure_time_seconds)
            except Exception:
                self._storage.discard_image(temporary)
                raise
        self._capture_operation_started(timeout_seconds)
        try:
            frame_metadata = self._camera.capture_file(
                temporary,
                timelapse=timelapse,
                exposure_time_seconds=exposure_time_seconds,
                timeout_seconds=timeout_seconds,
                ceiling=ceiling,
            )
            if not temporary.is_file() or temporary.stat().st_size == 0:
                raise CameraQError("capture_failed", "Camera produced an empty image.", 500)
            self._storage.commit_image(temporary, final_path)
        except Exception:
            self._storage.discard_image(temporary)
            raise
        finally:
            self._capture_operation_finished()
        captured_at = self._now_iso()
        self._storage.update_active(
            frames_captured=sequence,
            completed_frame_count=sequence,
            last_frame_at=captured_at,
            last_successful_frame_at=captured_at,
            last_successful_frame_number=sequence,
            consecutive_capture_failures=0,
        )
        return {
            "path": self._storage.display_path(final_path),
            "captured_at": captured_at,
            "frame_number": sequence,
            **(frame_metadata or {}),
        }

    def _record_capture_failure(
        self,
        exc: Exception,
        *,
        timeout_seconds: float,
        capture_attempt: int,
        recovery_attempt: int | None,
    ) -> None:
        occurred_at = self._now_iso()
        current = self._storage.active() or {}
        failures = list(current.get("capture_failures", []))
        frame_number = int(current.get("frames_captured", 0) or 0) + 1
        with self._lock:
            watchdog_timeout = self._watchdog_failure_pending
            self._watchdog_failure_pending = False
        failure_code = (
            "camera_capture_timeout"
            if watchdog_timeout
            else self._failure_code(exc)
        )
        failure = {
            "occurred_at": occurred_at,
            "frame_number": frame_number,
            "capture_attempt": capture_attempt,
            "recovery_attempt": recovery_attempt,
            "failure_code": failure_code,
            "failure_kind": (
                "timeout"
                if watchdog_timeout or self._is_timeout_failure(exc)
                else "exposure_control" if failure_code == "exposure_not_applied"
                else "storage" if failure_code.startswith("storage_") else "exception"
            ),
            "message": str(exc),
            "capture_timeout_seconds": round(timeout_seconds, 3),
            "watchdog_triggered_at": self._watchdog_triggered_at,
        }
        self._last_capture_failure_was_timeout = failure["failure_kind"] == "timeout"
        if failure["failure_kind"] in {"timeout", "exposure_control"} and current.get("mission_type") == "timelapse":
            # The failed slot was reserved before invoking the camera.
            with self._lock:
                failure["slot_index"] = self._status["next_capture_slot_index"] - 1
                skipped = self._status["skipped_capture_slots"] + 1
                self._status["skipped_capture_slots"] = skipped
                self._storage.update_active(skipped_capture_slots=skipped)
        failures.append(failure)
        consecutive = int(current.get("consecutive_capture_failures", 0)) + 1
        self._storage.record_error(
            f"{failure_code}: frame {frame_number}: {exc}"
        )
        self._storage.update_active(
            capture_failures=failures[-100:],
            consecutive_capture_failures=consecutive,
            watchdog_triggered_at=self._watchdog_triggered_at,
        )
        with self._lock:
            self._status["capture_failures"] = failures[-100:]
            self._status["consecutive_capture_failures"] = consecutive
            self._status["recovery_message"] = (
                "Camera timeout detected"
                if watchdog_timeout or self._is_timeout_failure(exc)
                else "Exposure did not settle. Slot skipped." if failure_code == "exposure_not_applied"
                else "Camera capture failure detected"
            )
        self._logger.error(
            "Camera capture failed: mission=%s frame=%s capture_attempt=%s "
            "recovery_attempt=%s failure_code=%s timeout_seconds=%.3f error=%s",
            current.get("mission_id"),
            frame_number,
            capture_attempt,
            recovery_attempt,
            failure_code,
            timeout_seconds,
            exc,
        )

    def _append_recovery_detail(self, detail: dict[str, Any]) -> None:
        current = self._storage.active() or {}
        details = list(current.get("recovery_attempt_details", []))
        details.append(detail)
        self._storage.update_active(recovery_attempt_details=details[-100:])

    def preview_window(self, settings: TimelapseConfig) -> dict[str, str]:
        now = self._now()
        start, finish = capture_window(settings, now)
        return {
            "start_at": self._timing_iso(start), "stop_at": self._timing_iso(finish),
            "start_label": local_label(start, now), "finish_label": local_label(finish, now),
        }

    def validate_plan(self, settings: TimelapseConfig) -> None:
        capture_window(settings, self._now())
        self._validate_exposure_plan(settings)

    def _validate_exposure_plan(self, settings: TimelapseConfig) -> None:
        shutter = settings.nighttime_target_seconds or settings.exposure_time_seconds
        validate_timelapse_timing(settings.interval_seconds, shutter)
        limits = self._camera.status().get("exposure_limits_seconds")
        if shutter and limits and not limits[0] <= shutter <= limits[1]:
            raise CameraQError("sensor_range", f"Sensor exposure range is {limits[0]}–{limits[1]} s.")
        if shutter > settings.duration_seconds:
            raise CameraQError("invalid_duration", "The exposure must fit inside the capture window.")
        if shutter and settings.interval_seconds < 2 * shutter + 2 and not settings.allow_skipped_slots:
            raise CameraQError("cadence_risk", "Increase the interval or accept possible skipped slots.")

    def start_timelapse(
        self,
        *,
        mission_name: str | None,
        committed: dict[str, Any] | None = None,
        interval_seconds: Any = None,
        duration_hours: Any = None,
        duration_minutes: Any = None,
        duration_seconds: Any = None,
        frame_count: Any = None,
        exposure_time_seconds: Any = None,
        scheduled_start_at: Any = None,
        start_options: dict[str, Any] | None = None,
        adaptive_exposure: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            if self._status["state"] in self.ACTIVE_STATES:
                raise StateConflictError(
                    "timelapse_already_active",
                    "A time-lapse mission is already scheduled or running.",
                )

            if not isinstance(adaptive_exposure, bool):
                raise CameraQError("invalid_exposure_mode", "adaptive_exposure must be a boolean.", 400)
            defaults = self._config.get().timelapse
            if committed is not None:
                if not defaults.exposure_mode or committed != defaults.to_dict():
                    raise StateConflictError("configuration_changed", "Configuration changed. Reload and verify before starting.")
                self._validate_exposure_plan(defaults)
                adaptive_exposure = defaults.exposure_mode == "adaptive"
            settings_values: dict[str, Any] = {
                **(start_options or {}),
                "scheduled_start_at": scheduled_start_at,
                "interval_seconds": defaults.interval_seconds
                if interval_seconds is None
                else interval_seconds,
                "exposure_time_seconds": (
                    0 if adaptive_exposure and exposure_time_seconds is None
                    else defaults.exposure_time_seconds if exposure_time_seconds is None
                    else exposure_time_seconds
                ),
                "output_frame_rate": defaults.output_frame_rate,
            }
            if duration_hours is not None or duration_minutes is not None:
                settings_values["duration_seconds"] = mission_duration_seconds(
                    0 if duration_hours is None else duration_hours,
                    0 if duration_minutes is None else duration_minutes,
                )
            elif duration_seconds is not None:
                settings_values["duration_seconds"] = duration_seconds
            elif frame_count is not None:
                # Deprecated schema-v2 compatibility. New clients send duration.
                settings_values["frame_count"] = frame_count
            else:
                settings_values["duration_seconds"] = defaults.duration_seconds
            settings = defaults if committed is not None else TimelapseConfig.from_dict(settings_values)
            validate_timelapse_timing(
                settings.interval_seconds,
                settings.exposure_time_seconds,
            )
            if adaptive_exposure:
                if settings.exposure_time_seconds != 0 or settings.interval_seconds < MIN_INTERVAL_SECONDS:
                    raise CameraQError(
                        "invalid_exposure_mode",
                        "Adaptive exposure requires exposure time zero and an interval of at least 1 second.",
                        400,
                    )
                try:
                    self._adaptive_controller(settings)
                except ValueError as exc:
                    raise CameraQError("invalid_exposure_mode", str(exc), 400) from exc
            start, stop_at = capture_window(settings, self._now())
            scheduled = start if settings.start_mode != "now" else None
            mission = self._create_mission(
                mission_name if mission_name is not None else "timelapse",
                mission_type="timelapse",
                timelapse_settings=settings,
            )
            mission = self._storage.update_active(
                initial_capture_settings=settings.to_dict(), adaptive_exposure=adaptive_exposure,
            )
            self._stop_event.clear()
            self._schedule_wake.clear()
            self._ended_monotonic = None
            actual_start = None if scheduled else start
            status_mission = dict(mission)
            status_mission.update(
                scheduled_start_at=(
                    scheduled.isoformat() if scheduled else None
                ),
                actual_start_at=(
                    self._timing_iso(actual_start)
                    if actual_start is not None
                    else None
                ),
                started_at=(
                    self._timing_iso(actual_start)
                    if actual_start is not None
                    else None
                ),
                stop_at=self._timing_iso(stop_at),
                estimated_frames=settings.estimated_frames,
            )
            self._status = self._status_from_mission(
                status_mission,
                settings,
                state="scheduled" if scheduled else "running",
                stop_at=stop_at,
            )

            if scheduled is not None:
                self._storage.update_active(
                    status="scheduled",
                    scheduled_start_at=self._status["scheduled_start_at"],
                    capture_settings=settings.to_dict(),
                    requested_duration_seconds=settings.duration_seconds,
                    requested_duration_hours=settings.duration_hours,
                    requested_duration_minutes=settings.duration_minutes,
                    stop_at=self._timing_iso(stop_at),
                    estimated_frames=settings.estimated_frames,
                    requested_frame_count=settings.estimated_frames,
                    calculated_requested_frame_count=settings.estimated_frames,
                    expected_frame_estimate=settings.estimated_frames,
                    captured_frames=0,
                    skipped_capture_slots=0,
                    next_capture_slot_index=0,
                    completion_reason=None,
                )
                self._start_scheduler_thread(settings, scheduled)
                self._logger.info(
                    "Time-lapse scheduled for %s.",
                    self._format_local_event_time(scheduled),
                )
                return self.status()

            if not self._begin_running_locked(
                settings,
                actual_start=actual_start,
                stop_at=stop_at,
                slot_origin=actual_start,
                restoring=False,
            ):
                raise CameraQError(
                    "timelapse_start_failed",
                    f"Time-lapse failed to start: {self._status['error']}",
                    500,
                )
            self._thread = threading.Thread(
                target=self._run_timelapse,
                args=(settings,),
                name="cameraq-timelapse",
                daemon=True,
            )
            self._thread.start()
            self._logger.info(
                "Time-lapse mission started: %s (path=%s, frames=%s, interval=%s seconds, exposure=%s seconds).",
                mission["mission_id"],
                mission["storage_path"],
                settings.estimated_frames,
                settings.interval_seconds,
                settings.exposure_time_seconds,
            )
            return self.status()

    def _start_scheduler_thread(
        self, settings: TimelapseConfig, scheduled: datetime
    ) -> None:
        self._preview_video.suspend_for_capture()
        self._scheduled_video_hold = True
        self._thread = threading.Thread(
            target=self._await_scheduled_start,
            args=(settings, scheduled),
            name="cameraq-timelapse-scheduler",
            daemon=True,
        )
        self._thread.start()

    def _await_scheduled_start(
        self, settings: TimelapseConfig, scheduled: datetime
    ) -> None:
        while not self._shutdown_event.is_set():
            with self._lock:
                if self._status["state"] != "scheduled" or self._thread is not threading.current_thread():
                    return
            remaining = (scheduled - self._now()).total_seconds()
            if remaining <= 0:
                break
            self._schedule_wake.wait(min(remaining, self._scheduler_poll_seconds))
            self._schedule_wake.clear()

        with self._lock:
            if (self._shutdown_event.is_set() or self._status["state"] != "scheduled"
                    or self._thread is not threading.current_thread()):
                return
            stop_at = self._parse_persisted_timestamp(
                self._status.get("stop_at"), "stop_at", allow_legacy_naive=False
            )
            if self._now() >= stop_at:
                self._finalize_capture_phase(
                    terminal_state="completed",
                    completion_reason="scheduled_window_expired",
                    settings=settings,
                )
                return
            actual_start_time = self._now()
            if not self._begin_running_locked(
                settings,
                actual_start=actual_start_time,
                stop_at=stop_at,
                slot_origin=scheduled,
                restoring=False,
            ):
                return
            actual_start = self._status["actual_start_at"]
        self._logger.info(
            "Scheduled time-lapse started at %s.",
            self._format_local_event_time(datetime.fromisoformat(actual_start)),
        )
        self._run_timelapse(settings)

    def _begin_running_locked(
        self,
        settings: TimelapseConfig,
        *,
        actual_start: datetime,
        stop_at: datetime,
        slot_origin: datetime,
        restoring: bool,
    ) -> bool:
        camera_started = False
        self._configure_runtime_timing(
            actual_start=actual_start,
            stop_at=stop_at,
            slot_origin=slot_origin,
        )
        current = self._storage.active() or {}
        stored_next_slot = int(
            current.get(
                "next_capture_slot_index",
                int(current.get("frames_captured", 0) or 0)
                + int(current.get("skipped_capture_slots", 0) or 0),
            )
            or 0
        )
        skipped = int(current.get("skipped_capture_slots", 0) or 0)
        # Only a resumed running mission must skip a partially elapsed slot.
        # A newly fired schedule wakes slightly after its target. Treat it as
        # a fresh start and let the post-setup check skip fully missed intervals.
        if restoring:
            elapsed_from_origin = max(
                0.0, (self._now() - slot_origin).total_seconds()
            )
            first_available_slot = max(
                0,
                math.ceil(
                    (elapsed_from_origin / settings.interval_seconds) - 1e-9
                ),
            )
            if first_available_slot > stored_next_slot:
                skipped += first_available_slot - stored_next_slot
                stored_next_slot = first_available_slot
        actual_start_iso = self._timing_iso(actual_start)
        stop_at_iso = self._timing_iso(stop_at)
        self._status.update(
            state="running",
            started_at=actual_start_iso,
            actual_start_at=actual_start_iso,
            stop_at=stop_at_iso,
            estimated_completion_at=stop_at_iso,
            skipped_capture_slots=skipped,
            next_capture_slot_index=stored_next_slot,
            error=None,
            failure_code=None,
            failure_message=None,
        )
        self._storage.update_active(
            status="running",
            capture_settings=settings.to_dict(),
            actual_start_at=actual_start_iso,
            stop_at=stop_at_iso,
            requested_duration_seconds=settings.duration_seconds,
            requested_duration_hours=settings.duration_hours,
            requested_duration_minutes=settings.duration_minutes,
            estimated_frames=settings.estimated_frames,
            requested_frame_count=settings.estimated_frames,
            calculated_requested_frame_count=settings.estimated_frames,
            expected_frame_estimate=settings.estimated_frames,
            skipped_capture_slots=skipped,
            next_capture_slot_index=stored_next_slot,
            failure_code=None,
            failure_message=None,
            partial_preview=False,
            completion_reason=None,
        )
        # A scheduled mission already holds the encoder until capture ends.
        if self._scheduled_video_hold:
            self._scheduled_video_hold = False
        else:
            self._preview_video.suspend_for_capture()
        try:
            self._camera.begin_timelapse(settings.exposure_time_seconds)
            camera_started = True
            elapsed_after_setup = max(
                0.0, (self._now() - slot_origin).total_seconds()
            )
            if elapsed_after_setup >= settings.interval_seconds:
                first_after_setup = max(
                    0,
                    math.ceil(
                        (elapsed_after_setup / settings.interval_seconds)
                        - 1e-9
                    ),
                )
                current_next = int(
                    self._status.get("next_capture_slot_index", 0) or 0
                )
                if first_after_setup > current_next:
                    newly_skipped = first_after_setup - current_next
                    skipped = int(
                        self._status.get("skipped_capture_slots", 0) or 0
                    ) + newly_skipped
                    self._status["skipped_capture_slots"] = skipped
                    self._status["next_capture_slot_index"] = first_after_setup
                    self._storage.update_active(
                        skipped_capture_slots=skipped,
                        next_capture_slot_index=first_after_setup,
                    )
            return True
        except Exception as exc:
            if camera_started:
                self._camera.end_timelapse(failed=True)
            self._status.update(
                error=str(exc),
                failure_code="camera_initialization_failed",
                failure_message=str(exc),
            )
            self._storage.record_error(str(exc))
            self._preview_video.resume_after_capture()
            self._finalize_capture_phase(
                terminal_state="failed",
                completion_reason="capture_error",
                settings=settings,
                failure_code="camera_initialization_failed",
                failure_message=str(exc),
            )
            self._logger.exception(
                "Time-lapse mission failed to start: %s", self._status["mission_id"]
            )
            return False

    @staticmethod
    def _exposure_history_value(exposure_time_seconds: float) -> str | float:
        return (
            "auto"
            if exposure_time_seconds == 0
            else float(exposure_time_seconds)
        )

    @staticmethod
    def _exposure_log_value(exposure_time_seconds: float) -> str:
        return (
            "Auto"
            if exposure_time_seconds == 0
            else f"{exposure_time_seconds:.1f} s"
        )

    def _require_running_exposure_locked(self) -> tuple[float, str]:
        if self._status.get("state") not in {"running", "recovering_camera"}:
            raise StateConflictError("no_active_mission", "No active mission.")
        mission_id = self._status.get("mission_id")
        if not isinstance(mission_id, str) or not mission_id:
            raise StateConflictError("no_active_mission", "No active mission.")
        exposure = self._status.get("exposure_time_seconds")
        if not isinstance(exposure, (int, float)):
            raise StateConflictError("no_active_mission", "No active mission.")
        return float(exposure), mission_id

    def _exposure_status(
        self,
        metadata: dict[str, Any],
        *,
        changed: bool | None = None,
        old_exposure_time_seconds: float | None = None,
        changed_at: str | None = None,
    ) -> dict[str, Any]:
        exposure = float(metadata.get("exposure_time_seconds", 0.0) or 0.0)
        result: dict[str, Any] = {
            "mode": "auto" if exposure == 0 else "manual",
            **({"adaptive_exposure": True,
                "actual_exposure_seconds": self._status["actual_exposure_seconds"]}
               if metadata.get("adaptive_exposure") else {}),
            "exposure_time_seconds": exposure,
            "mission_id": metadata.get("mission_id"),
            "mission_name": metadata.get("name") or metadata.get("mission_id"),
        }
        if changed is not None:
            result["changed"] = changed
            result["old_exposure_time_seconds"] = old_exposure_time_seconds
            result["changed_at"] = changed_at
        return result

    def live_exposure(self) -> dict[str, Any]:
        with self._lock:
            _exposure, mission_id = self._require_running_exposure_locked()
            metadata = self._storage.active()
            if metadata is None or metadata.get("mission_id") != mission_id:
                raise StateConflictError("no_active_mission", "No active mission.")
            return self._exposure_status(metadata)

    def set_live_exposure(
        self,
        exposure_time_seconds: Any,
        *,
        source_command: str,
    ) -> dict[str, Any]:
        try:
            selected = validate_exposure_time_seconds(exposure_time_seconds)
        except CameraQError as exc:
            raise CameraQError(
                "invalid_exposure",
                "Exposure must be auto or positive seconds.",
                400,
            ) from exc

        with self._lock:
            previous, mission_id = self._require_running_exposure_locked()
            current = self._storage.active()
            if current is None or current.get("mission_id") != mission_id:
                raise StateConflictError("no_active_mission", "No active mission.")
            if selected == previous and not self._status["adaptive_exposure"]:
                return self._exposure_status(
                    current,
                    changed=False,
                    old_exposure_time_seconds=previous,
                )

            overriding_adaptive = self._status["adaptive_exposure"]
            changed_at = self._now_iso()
            capture_settings = dict(current.get("capture_settings") or {})
            capture_settings["exposure_time_seconds"] = selected
            if capture_settings.get("exposure_mode"):
                # A terminal override can specify seconds without a known lens.
                mode = "manual" if selected else "auto"
                capture_settings.update(
                    exposure_mode=None if selected and not capture_settings.get("lens_mm") else mode,
                    nighttime_target_seconds=None,
                )
            exposure_changes = list(current.get("exposure_changes") or [])
            exposure_changes.append(
                {
                    "time": changed_at,
                    "old": self._exposure_history_value(previous),
                    "new": self._exposure_history_value(selected),
                    "command": source_command,
                    **({"overrode_adaptive": True} if overriding_adaptive else {}),
                }
            )
            metadata = self._storage.update_active(
                exposure_time_seconds=selected,
                capture_settings=capture_settings,
                exposure_changes=exposure_changes,
                **({"adaptive_exposure": False} if overriding_adaptive else {}),
            )
            self._status["adaptive_exposure"] = False
            self._status.update(exposure_mode="manual" if selected else "auto",
                                nighttime_target_seconds=None, controller_state="Operator override")
            self._status["exposure_time_seconds"] = selected
            self._status["exposure_changes"] = exposure_changes
            self._logger.info(
                "Exposure changed: %s -> %s. User: %s. Mission: %s.",
                self._exposure_log_value(previous),
                self._exposure_log_value(selected),
                source_command,
                mission_id,
            )
            result = self._exposure_status(
                metadata,
                changed=True,
                old_exposure_time_seconds=previous,
                changed_at=changed_at,
            )
            if overriding_adaptive:
                result["overrode_adaptive"] = True
            return result

    def _skip_missed_slots_locked(self, settings: TimelapseConfig) -> None:
        origin = self._slot_origin_monotonic
        deadline = self._stop_deadline_monotonic
        if origin is None or deadline is None:
            return
        slot_index = int(self._status.get("next_capture_slot_index", 0) or 0)
        target = origin + slot_index * settings.interval_seconds
        now = self._monotonic()
        if target >= now or target >= deadline:
            return
        missed = max(
            1,
            math.ceil(
                ((now - target) / settings.interval_seconds) - 1e-9
            ),
        )
        eligible_before_stop = max(
            0,
            math.ceil(
                ((deadline - target) / settings.interval_seconds) - 1e-9
            ),
        )
        missed = min(missed, eligible_before_stop)
        if missed <= 0:
            return
        skipped = int(self._status.get("skipped_capture_slots", 0) or 0) + missed
        slot_index += missed
        self._status["skipped_capture_slots"] = skipped
        self._status["next_capture_slot_index"] = slot_index
        self._storage.update_active(
            skipped_capture_slots=skipped,
            next_capture_slot_index=slot_index,
        )

    def _finalize_capture_phase(
        self,
        *,
        terminal_state: str,
        completion_reason: str,
        settings: TimelapseConfig,
        failure_code: str | None = None,
        failure_message: str | None = None,
    ) -> bool:
        preview_mission_id: str | None = None
        partial_preview = False
        with self._lock:
            mission = self._storage.active()
            if (
                mission is None
                or mission.get("mission_id") != self._status.get("mission_id")
            ):
                return False
            if mission.get("capture_finalized_at"):
                return False

            completed = self._now()
            completed_iso = self._timing_iso(completed)
            actual_start_value = (
                mission.get("actual_start_at") or mission.get("started_at")
            )
            actual_start = (
                self._parse_persisted_timestamp(
                    actual_start_value, "actual_start_at"
                )
                if actual_start_value
                else None
            )
            actual_duration = self._actual_duration_seconds(
                actual_start, completed
            )
            frames = int(
                mission.get(
                    "captured_frames", mission.get("frames_captured", 0)
                )
                or 0
            )
            selected_reason = mission.get("completion_reason") or completion_reason
            stopped_by_user = bool(
                mission.get("user_stopped") or selected_reason == "user_stopped"
            )
            if stopped_by_user and frames == 0 and terminal_state == "completed":
                terminal_state = "cancelled"
            capture_completed = terminal_state == "completed"
            completed_early = capture_completed and stopped_by_user
            partial_preview = terminal_state == "failed" and frames > 0
            should_queue_preview = (
                (terminal_state == "completed" and frames > 0)
                or partial_preview
            )
            persisted_status = (
                "generating_preview"
                if terminal_state == "completed" and should_queue_preview
                else terminal_state
            )
            preview_state = (
                "queued" if should_queue_preview else "not_available"
            )
            preview_error = (
                "Preview video is unavailable because no usable frames were captured."
                if stopped_by_user and frames == 0
                else None
            )
            queued_at = completed_iso if should_queue_preview else None
            values: dict[str, Any] = {
                "status": persisted_status,
                "ended_at": (
                    None
                    if persisted_status == "generating_preview"
                    else completed_iso
                ),
                "actual_completed_at": completed_iso,
                "capture_finalized_at": completed_iso,
                "actual_duration_seconds": actual_duration,
                "frame_capture_completed": capture_completed,
                "frame_capture_completed_at": completed_iso,
                "capture_ended_at": completed_iso,
                "completed_frame_count": frames,
                "captured_frames": frames,
                "estimated_frames": settings.estimated_frames,
                "expected_frame_estimate": settings.estimated_frames,
                "completion_reason": selected_reason,
                "completed_early": completed_early,
                "user_stopped": stopped_by_user,
                "cancelled_at": (
                    completed_iso if terminal_state == "cancelled" else None
                ),
                "failure_at": (
                    completed_iso if terminal_state == "failed" else None
                ),
                "failure_code": (
                    failure_code or "capture_failed"
                    if terminal_state == "failed"
                    else None
                ),
                "failure_message": (
                    failure_message or "Camera capture failed."
                    if terminal_state == "failed"
                    else None
                ),
                "partial_preview": partial_preview,
                "preview_video_state": preview_state,
                "preview_video_filename": StorageService.PREVIEW_VIDEO_FILENAME,
                "preview_video_path": (
                    f"images/{StorageService.PREVIEW_VIDEO_FILENAME}"
                ),
                "preview_video_error": preview_error,
                "preview_generation_queued": should_queue_preview,
                "preview_generation_queued_at": queued_at,
            }
            metadata = self._storage.update_active(**values)
            if self._scheduled_video_hold:
                self._scheduled_video_hold = False
                self._preview_video.resume_after_capture()
            self._ended_monotonic = self._monotonic()
            self._stop_deadline_monotonic = None
            self._progress_deadline_monotonic = None
            self._capture_deadline_monotonic = None
            self._status.update(
                state=persisted_status,
                frames_captured=frames,
                captured_frames=frames,
                estimated_completion_at=None,
                actual_completed_at=completed_iso,
                actual_duration_seconds=actual_duration,
                completion_reason=selected_reason,
                completed_early=completed_early,
                user_stopped=stopped_by_user,
                frame_capture_completed=capture_completed,
                preview_video_state=preview_state,
                preview_video_error=preview_error,
                partial_preview=partial_preview,
                failure_code=metadata.get("failure_code"),
                failure_message=metadata.get("failure_message"),
                error=metadata.get("failure_message"),
            )
            if should_queue_preview:
                preview_mission_id = str(mission.get("mission_id"))

        if preview_mission_id is not None:
            self._preview_video.enqueue(
                preview_mission_id,
                partial=partial_preview,
            )
        return True

    def _adaptive_controller(self, settings: TimelapseConfig) -> AdaptiveExposure:
        limits = self._camera.status().get("exposure_limits_seconds")
        return AdaptiveExposure(settings.interval_seconds, limits, settings.nighttime_target_seconds)

    def _record_exposure(
        self, controller: AdaptiveExposure | None, result: dict[str, Any],
        requested: float, elapsed: float, slot: int, settings: TimelapseConfig,
    ) -> None:
        image_path = self._config.project_root / result["path"]
        actual = result.get("actual_exposure_seconds")
        mode = "adaptive" if controller else "manual" if requested else "auto"
        reading = {
            "controller_state": "Fixed shutter" if requested else "Native metering",
            "requested_exposure_seconds": requested,
            "actual_exposure_seconds": actual,
        }
        try:
            if controller:
                reading.update(controller.observe(
                    image_path, actual, result.get("analogue_gain"), result.get("digital_gain")
                ))
            else:
                reading.update(scene_statistics(image_path))
        except (OSError, ValueError) as exc:
            reading["controller_state"] = "Metering unavailable"
            self._logger.warning("Frame metering failed: %s", exc)
        with self._lock:
            # Include JPEG metering in the time consumed by this slot.
            self._skip_missed_slots_locked(settings)
            skipped = self._status["skipped_capture_slots"]
            active = self._status["adaptive_exposure"]
            if not self._status["exposure_changes"] or (
                not controller and self._status["exposure_time_seconds"] == requested
            ):
                self._status.update(
                    actual_exposure_seconds=actual,
                    analogue_gain=result.get("analogue_gain"),
                    controller_state=reading["controller_state"],
                    target_reached=reading.get("target_reached"),
                    exposure_limit=reading.get("exposure_limit"),
                )
        row = {
            "timestamp": result["captured_at"],
            "frame_number": result["frame_number"],
            "slot_index": slot,
            "skipped_slots_total": skipped,
            "exposure_mode": mode,
            "analogue_gain": result.get("analogue_gain"),
            "digital_gain": result.get("digital_gain"),
            "settling_frames_discarded": result.get("settling_frames_discarded"),
            "submitted_exposure_us": result.get("submitted_exposure_us"),
            "exposure_verification": result.get("exposure_verification"),
            "frame_duration_us": result.get("frame_duration_us"),
            "sensor_timestamp_ns": result.get("sensor_timestamp_ns"),
            "settling_seconds": result.get("settling_seconds"),
            "capture_processing_seconds": round(elapsed, 6),
            "controller_active": active,
            "nighttime_target_seconds": controller.target if controller else None,
            **reading,
        }
        # Keep the adaptive log path readable by existing Library and analysis clients.
        filename = "adaptive-exposure.jsonl" if controller else "exposure.jsonl"
        try:
            with (image_path.parent.parent / "logs" / filename).open("a", encoding="utf-8") as log:
                log.write(json.dumps(row, separators=(",", ":")) + "\n")
        except OSError as exc:
            self._logger.warning("Exposure telemetry write failed: %s", exc)

    def _run_timelapse(
        self,
        settings: TimelapseConfig,
        *,
        restoring: bool = False,
    ) -> None:
        failed = False
        terminal_state = "completed"
        completion_reason = "scheduled_duration_reached"
        failure_code: str | None = None
        failure_message: str | None = None
        try:
            with self._lock:
                controller = (
                    self._adaptive_controller(settings) if self._status["adaptive_exposure"] else None
                )
                if restoring and controller and controller.target:
                    # Resume near the last shutter even after a nighttime restart.
                    previous = (self._storage.active() or {}).get("adaptive_request_seconds")
                    if isinstance(previous, (float, int)) and controller.minimum <= previous <= controller.maximum:
                        controller.next_exposure = previous
            while True:
                with self._lock:
                    self._ensure_frame_may_start_locked(0.0)
                    origin = self._slot_origin_monotonic
                    deadline = self._stop_deadline_monotonic
                    if origin is None or deadline is None:
                        raise CameraQError(
                            "invalid_mission_timing",
                            "Runtime mission timing is unavailable.",
                            500,
                        )
                    slot_index = int(
                        self._status.get("next_capture_slot_index", 0) or 0
                    )
                    target = origin + slot_index * settings.interval_seconds
                    planned_exposure = (
                        controller.next_exposure if controller and self._status["adaptive_exposure"]
                        else float(self._status["exposure_time_seconds"])
                    )
                capture_timeout = self._capture_timeout_seconds(planned_exposure)
                self._set_expected_progress_deadline(target, capture_timeout)
                delay = max(
                    0.0,
                    min(target, deadline) - self._monotonic(),
                )
                if self._wait_provider(self._stop_event, delay):
                    raise _CaptureCancelled()

                with self._lock:
                    adaptive_frame = controller is not None and self._status["adaptive_exposure"]
                    frame_exposure = (
                        controller.next_exposure if adaptive_frame
                        else float(self._status["exposure_time_seconds"])
                    )
                    self._ensure_frame_may_start_locked(frame_exposure)
                    if self._monotonic() + 1e-9 < target:
                        continue
                    # Reserve this nominal slot before camera invocation so a
                    # restart never repeats or catches up the same slot.
                    self._status["next_capture_slot_index"] = slot_index + 1
                    self._storage.update_active(
                        next_capture_slot_index=slot_index + 1,
                        **({"adaptive_request_seconds": frame_exposure} if adaptive_frame else {}),
                    )
                capture_timeout = self._capture_timeout_seconds(frame_exposure)
                self._set_expected_progress_deadline(target, capture_timeout)
                capture_started = self._monotonic()
                try:
                    result = self._capture_frame(
                        timelapse=True,
                        exposure_time_seconds=frame_exposure,
                        ceiling=controller.target if adaptive_frame else None,
                        settings=settings,
                    )
                except CameraQError as exc:
                    if exc.code != "exposure_not_applied":
                        raise
                    # Bound repeated control failures without reopening a responsive
                    # camera. Only an actual saved frame resets this streak.
                    with self._lock:
                        streak = self._status["consecutive_capture_failures"]
                        if streak > self._config.get().reliability.max_recovery_attempts:
                            raise CameraQError(
                                "exposure_control_exhausted",
                                f"Exposure controls failed {streak} consecutive times. {exc}", 500,
                            ) from exc
                        self._skip_missed_slots_locked(settings)
                        self._status["state"] = "running"
                        self._storage.update_active(status="running")
                    continue
                slot_index = result.get("retry_slot", slot_index)
                elapsed = self._monotonic() - capture_started
                with self._lock:
                    self._status["frames_captured"] = result["frame_number"]
                    self._status["captured_frames"] = result["frame_number"]
                    self._status["last_frame_at"] = result["captured_at"]
                    self._status["last_successful_frame_at"] = result["captured_at"]
                    self._status["last_successful_frame_number"] = result[
                        "frame_number"
                    ]
                    self._status["consecutive_capture_failures"] = 0
                    if self._status.get("recovery_message") == "Exposure did not settle. Slot skipped.":
                        self._status["recovery_message"] = None
                self._record_exposure(
                    controller if adaptive_frame else None, result,
                    frame_exposure, elapsed, slot_index, settings,
                )
                self._logger.info(
                    "Time-lapse frame captured: %s (slot=%s).",
                    result["path"],
                    slot_index,
                )
        except _MissionDurationReached:
            if (not self._status["captured_frames"] and self._status["capture_failures"]
                    and self._status["capture_failures"][-1]["failure_kind"] == "exposure_control"):
                failed = True
                terminal_state = "failed"
                completion_reason = "capture_error"
                failure_code = "exposure_not_applied"
                failure_message = "No usable exposure before the capture deadline."
            else:
                terminal_state = "completed"
                completion_reason = "scheduled_duration_reached"
        except _CaptureCancelled:
            if self._shutdown_event.is_set():
                terminal_state = "cancelled"
                completion_reason = "service_shutdown"
            else:
                terminal_state = "completed"
                completion_reason = "user_stopped"
        except Exception as exc:
            failed = True
            terminal_state = "failed"
            completion_reason = "capture_error"
            failure_code = self._failure_code(exc)
            failure_message = str(exc)
            with self._lock:
                self._status.update(
                    error=failure_message,
                    failure_code=failure_code,
                    failure_message=failure_message,
                    recovery_message=(
                        "Mission ended after camera recovery failed"
                        if failure_code == "camera_recovery_exhausted" else failure_message
                    ),
                )
            self._storage.record_error(f"{failure_code}: {failure_message}")
            self._logger.exception("Time-lapse failed: %s", exc)
        finally:
            if self._camera.timelapse_active:
                self._camera.end_timelapse(failed=failed)
            self._preview_video.resume_after_capture()
            finalized = self._finalize_capture_phase(
                terminal_state=terminal_state,
                completion_reason=completion_reason,
                settings=settings,
                failure_code=failure_code,
                failure_message=failure_message,
            )
            with self._lock:
                frames = int(self._status["frames_captured"])
                mission_id = self._status["mission_id"]
                completed_value = self._status.get("actual_completed_at")
                finalized_state = self._status.get("state")
                finalized_reason = self._status.get("completion_reason")
            ended = (
                datetime.fromisoformat(completed_value)
                if completed_value
                else self._now()
            )
            if finalized and finalized_reason == "user_stopped" and frames > 0:
                self._logger.info(
                    "Time-lapse completed early at %s after a user stop and %s frames; "
                    "preview generation state=%s. Mission: %s.",
                    self._format_local_event_time(ended),
                    frames,
                    self._status.get("preview_video_state"),
                    mission_id,
                )
            elif finalized and finalized_reason == "user_stopped":
                self._logger.info(
                    "Time-lapse stopped at %s before any usable frames were captured. "
                    "Mission: %s.",
                    self._format_local_event_time(ended),
                    mission_id,
                )
            elif finalized and finalized_state in {"generating_preview", "completed"}:
                self._logger.info(
                    "Time-lapse capture window ended at %s after %s frames; "
                    "preview generation state=%s. Mission: %s.",
                    self._format_local_event_time(ended),
                    frames,
                    self._status.get("preview_video_state"),
                    mission_id,
                )
            elif finalized and finalized_state == "cancelled":
                self._logger.info(
                    "Running time-lapse stopped at %s after %s frames. Mission: %s.",
                    self._format_local_event_time(ended),
                    frames,
                    mission_id,
                )
            elif finalized:
                self._logger.error(
                    "Time-lapse failed at %s after %s frames; "
                    "partial_preview_queued=%s. Mission: %s.",
                    self._format_local_event_time(ended),
                    frames,
                    self._status.get("partial_preview"),
                    mission_id,
                )

    def stop_timelapse(self) -> dict[str, Any]:
        with self._lock:
            if self._status["state"] == "scheduled":
                mission = self._storage.active() or {}
                settings = TimelapseConfig.from_dict(
                    mission.get("capture_settings")
                    or self._config.get().timelapse.to_dict()
                )
                self._finalize_capture_phase(
                    terminal_state="cancelled",
                    completion_reason="user_cancelled",
                    settings=settings,
                )
                self._schedule_wake.set()
                self._logger.info("Scheduled time-lapse canceled before start.")
            elif self._status["state"] in {"running", "recovering_camera"}:
                requested_at = self._now_iso()
                self._storage.update_active(
                    status="stopping",
                    cancellation_requested_at=requested_at,
                    stop_requested_at=requested_at,
                    completion_reason="user_stopped",
                    user_stopped=True,
                )
                self._status["state"] = "stopping"
                self._status["completion_reason"] = "user_stopped"
                self._status["user_stopped"] = True
                self._status["stop_requested_at"] = requested_at
                self._stop_event.set()
                self._logger.info("Time-lapse stop requested.")
            return self.status()

    def status(self) -> dict[str, Any]:
        with self._lock:
            result = dict(self._status)
            now = self._now()
            actual_start_value = result.get("actual_start_at") or result.get(
                "started_at"
            )
            completed_value = result.get("actual_completed_at")
            actual_start = (
                self._parse_persisted_timestamp(
                    actual_start_value, "actual_start_at"
                )
                if actual_start_value
                else None
            )
            completed = (
                self._parse_persisted_timestamp(
                    completed_value, "actual_completed_at"
                )
                if completed_value
                else now
            )
            elapsed = (
                0.0
                if actual_start is None
                else max(0.0, (completed - actual_start).total_seconds())
            )
            result["elapsed_seconds"] = round(elapsed, 1)
            if result["state"] in {"running", "recovering_camera"}:
                stop_at = self._parse_persisted_timestamp(
                    result.get("stop_at"),
                    "stop_at",
                    allow_legacy_naive=False,
                )
                remaining = max(0.0, (stop_at - now).total_seconds())
                result["remaining_seconds"] = round(remaining, 1)
                result["estimated_completion_at"] = result.get("stop_at")
                result["finish_label"] = local_label(stop_at, now)
            elif result["state"] == "stopping":
                result["remaining_seconds"] = 0.0
                result["estimated_completion_at"] = None
            elif result["state"] in {
                "generating_preview",
                "completed",
                "cancelled",
                "failed",
            }:
                result["remaining_seconds"] = 0.0
            else:
                result["remaining_seconds"] = None
            requested_duration = result.get("requested_duration_seconds")
            progress = 0.0
            if (
                isinstance(requested_duration, (int, float))
                and requested_duration > 0
            ):
                boundary_value = (
                    result.get("scheduled_start_at")
                    or result.get("actual_start_at")
                    or result.get("started_at")
                )
                if boundary_value:
                    boundary = self._parse_persisted_timestamp(
                        boundary_value, "mission start boundary"
                    )
                    reference = completed if completed_value else now
                    progress = min(
                        100.0,
                        max(
                            0.0,
                            (reference - boundary).total_seconds()
                            / float(requested_duration)
                            * 100.0,
                        ),
                    )
            result["progress_percent"] = round(progress, 1)
            if result["state"] == "scheduled" and result["scheduled_start_at"]:
                scheduled = self._parse_persisted_timestamp(
                    result["scheduled_start_at"], "scheduled_start_at"
                )
                result["starts_in_seconds"] = round(
                    max(0.0, (scheduled - now).total_seconds()), 1
                )
                result["start_label"] = local_label(scheduled, now)
                result["finish_label"] = local_label(
                    self._parse_persisted_timestamp(result["stop_at"], "stop_at"), now
                )
                scheduled_offset = scheduled.strftime("%z")
                result["scheduled_timezone"] = scheduled.tzname() or "Local time"
                result["scheduled_utc_offset"] = (
                    f"{scheduled_offset[:3]}:{scheduled_offset[3:]}"
                    if scheduled_offset
                    else ""
                )
            else:
                result["starts_in_seconds"] = None
                result["scheduled_timezone"] = None
                result["scheduled_utc_offset"] = None
            offset = now.strftime("%z")
            formatted_offset = f"{offset[:3]}:{offset[3:]}" if offset else ""
            result["local_timezone"] = now.tzname() or "Local time"
            result["local_utc_offset"] = formatted_offset
            result["local_time"] = now.isoformat(timespec="seconds")
            result["server_time"] = result["local_time"]
            return result

    def shutdown(self) -> None:
        self._shutdown_event.set()
        self._schedule_wake.set()
        with self._lock:
            if self._status["state"] in {
                "running",
                "recovering_camera",
                "stopping",
            }:
                self._stop_event.set()
        self._camera.abort_for_application_shutdown()
        thread = self._thread
        if thread and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=5)
        watchdog = self._watchdog_thread
        if watchdog.is_alive() and watchdog is not threading.current_thread():
            watchdog.join(timeout=2)
        if self._camera.timelapse_active:
            self._camera.end_timelapse(failed=False)
        self._preview_video.shutdown()

    def _preview_video_updated(
        self, mission_id: str, metadata: dict[str, Any]
    ) -> None:
        with self._lock:
            if self._status.get("mission_id") != mission_id:
                return
            preview_state = metadata.get("preview_video_state")
            failed_mission = metadata.get("status") == "failed"
            self._status.update(
                state=(
                    "failed"
                    if failed_mission
                    else "completed"
                    if metadata.get("status") == "completed"
                    else "generating_preview"
                ),
                frame_capture_completed=metadata.get(
                    "frame_capture_completed", True
                ),
                preview_video_state=preview_state,
                preview_video_filename=metadata.get("preview_video_filename"),
                preview_video_path=metadata.get("preview_video_path"),
                preview_video_error=metadata.get("preview_video_error"),
                partial_preview=bool(metadata.get("partial_preview")),
                actual_completed_at=metadata.get("actual_completed_at"),
                actual_duration_seconds=metadata.get("actual_duration_seconds"),
                completion_reason=metadata.get("completion_reason"),
                completed_early=bool(metadata.get("completed_early")),
                user_stopped=bool(metadata.get("user_stopped")),
                stop_requested_at=metadata.get("stop_requested_at")
                or metadata.get("cancellation_requested_at"),
                error=(
                    metadata.get("failure_message")
                    if failed_mission
                    else None
                ),
            )
            if failed_mission and preview_state == "completed":
                self._status["recovery_message"] = "Partial preview available"
