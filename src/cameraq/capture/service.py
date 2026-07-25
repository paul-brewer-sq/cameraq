from __future__ import annotations

import threading
import time
from dataclasses import asdict
from datetime import datetime, timedelta
from typing import Any, Callable

from cameraq.camera.service import CameraService
from cameraq.capture.preview_video import PreviewVideoService
from cameraq.config import (
    ConfigService,
    TimelapseConfig,
    mission_duration_seconds,
    validate_exposure_time_seconds,
    validate_timelapse_timing,
)
from cameraq.errors import CameraQError, StateConflictError
from cameraq.storage import StorageService


class CaptureService:
    ACTIVE_STATES = {"scheduled", "running", "stopping"}

    def __init__(
        self,
        camera: CameraService,
        storage: StorageService,
        config: ConfigService,
        logger: Any,
        *,
        now_provider: Callable[[], datetime] | None = None,
        scheduler_poll_seconds: float = 0.25,
        ffmpeg_locator: Callable[[str], str | None] | None = None,
        preview_process_factory: Callable[..., Any] | None = None,
    ) -> None:
        self._camera = camera
        self._storage = storage
        self._config = config
        self._logger = logger
        self._now_provider = now_provider or (lambda: datetime.now().astimezone())
        self._scheduler_poll_seconds = scheduler_poll_seconds
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._schedule_wake = threading.Event()
        self._shutdown_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._started_monotonic: float | None = None
        self._ended_monotonic: float | None = None
        self._estimated_completion_monotonic: float | None = None
        self._status = self._idle_status()
        self._preview_video = PreviewVideoService(
            storage,
            logger,
            update_callback=self._preview_video_updated,
            ffmpeg_locator=ffmpeg_locator,
            process_factory=preview_process_factory,
        )
        self._restore_persisted_mission()

    @staticmethod
    def _idle_status() -> dict[str, Any]:
        return {
            "state": "not_started",
            "mission_id": None,
            "frames_captured": 0,
            "total_frames": 0,
            "interval_seconds": None,
            "exposure_time_seconds": None,
            "requested_duration_seconds": None,
            "requested_duration_hours": None,
            "requested_duration_minutes": None,
            "capture_span_seconds": None,
            "output_frame_rate": None,
            "estimated_video_duration_seconds": None,
            "scheduled_start_at": None,
            "started_at": None,
            "last_frame_at": None,
            "estimated_completion_at": None,
            "destination": None,
            "error": None,
            "frame_capture_completed": False,
            "preview_video_state": "not_applicable",
            "preview_video_filename": None,
            "preview_video_path": None,
            "preview_video_error": None,
        }

    def _now(self) -> datetime:
        selected = self._now_provider()
        if selected.tzinfo is None:
            return selected.astimezone()
        return selected.astimezone()

    def _now_iso(self) -> str:
        return self._now().isoformat(timespec="seconds")

    def _parse_scheduled_start(self, value: Any, *, require_future: bool) -> datetime | None:
        if value is None or value == "":
            return None
        if not isinstance(value, str):
            raise CameraQError(
                "invalid_scheduled_start",
                "Scheduled start must be a local date and time.",
                400,
            )
        try:
            scheduled = datetime.fromisoformat(value.strip())
            scheduled = scheduled.astimezone()
        except (TypeError, ValueError) as exc:
            raise CameraQError(
                "invalid_scheduled_start",
                "Scheduled start must be a valid local date and time.",
                400,
            ) from exc
        if require_future and scheduled <= self._now():
            raise CameraQError(
                "scheduled_start_not_future",
                "Scheduled start must be in the future according to the Raspberry Pi local clock.",
                400,
            )
        return scheduled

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
            "total_frames": settings.frame_count,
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

    def _restore_persisted_mission(self) -> None:
        mission = self._storage.active()
        if mission is None or mission.get("mission_type") != "timelapse":
            return
        if (
            mission.get("status") == "completed"
            and mission.get("frame_capture_completed") is True
        ):
            stored_settings = mission.get("capture_settings") or {}
            try:
                settings = (
                    TimelapseConfig.from_dict(stored_settings)
                    if stored_settings
                    else self._config.get().timelapse
                )
                settings_status = self._settings_status(settings)
            except Exception:
                settings_status = self._settings_status(self._config.get().timelapse)
            self._status = {
                "state": "completed",
                "mission_id": mission.get("mission_id"),
                "frames_captured": mission.get("frames_captured", 0),
                **settings_status,
                "scheduled_start_at": mission.get("scheduled_start_at"),
                "started_at": mission.get("started_at"),
                "last_frame_at": mission.get("last_frame_at"),
                "estimated_completion_at": None,
                "destination": mission.get("storage_path"),
                "error": None,
                "frame_capture_completed": True,
                "preview_video_state": mission.get("preview_video_state", "failed"),
                "preview_video_filename": mission.get("preview_video_filename"),
                "preview_video_path": mission.get("preview_video_path"),
                "preview_video_error": mission.get("preview_video_error"),
            }
            return
        if mission.get("status") == "running":
            ended_at = self._now_iso()
            message = "The running time-lapse was interrupted by an application restart."
            self._storage.record_error(message)
            self._storage.update_active(status="failed", ended_at=ended_at)
            self._status.update(
                state="failed",
                mission_id=mission.get("mission_id"),
                frames_captured=mission.get("frames_captured", 0),
                destination=mission.get("storage_path"),
                error=message,
                frame_capture_completed=False,
                preview_video_state=mission.get(
                    "preview_video_state", "awaiting_capture"
                ),
            )
            self._logger.error("%s Mission: %s", message, mission.get("mission_id"))
            return
        if mission.get("status") != "scheduled":
            return
        try:
            stored_settings = mission.get("capture_settings") or {}
            settings = (
                TimelapseConfig.from_dict(stored_settings)
                if stored_settings
                else self._config.get().timelapse
            )
            scheduled = self._parse_scheduled_start(
                mission.get("scheduled_start_at"), require_future=False
            )
            if scheduled is None:
                raise CameraQError(
                    "invalid_scheduled_start", "Scheduled mission has no start time.", 400
                )
        except Exception as exc:
            ended_at = self._now_iso()
            self._storage.record_error(str(exc))
            self._storage.update_active(status="failed", ended_at=ended_at)
            self._status.update(
                state="failed",
                mission_id=mission.get("mission_id"),
                destination=mission.get("storage_path"),
                error=str(exc),
                frame_capture_completed=False,
                preview_video_state=mission.get(
                    "preview_video_state", "awaiting_capture"
                ),
            )
            self._logger.exception(
                "Scheduled time-lapse could not be restored: %s", mission.get("mission_id")
            )
            return

        self._status = {
            "state": "scheduled",
            "mission_id": mission.get("mission_id"),
            "frames_captured": mission.get("frames_captured", 0),
            **self._settings_status(settings),
            "scheduled_start_at": scheduled.isoformat(timespec="seconds"),
            "started_at": None,
            "last_frame_at": mission.get("last_frame_at"),
            "estimated_completion_at": None,
            "destination": mission.get("storage_path"),
            "error": None,
            "frame_capture_completed": False,
            "preview_video_state": mission.get(
                "preview_video_state", "awaiting_capture"
            ),
            "preview_video_filename": mission.get("preview_video_filename"),
            "preview_video_path": mission.get("preview_video_path"),
            "preview_video_error": mission.get("preview_video_error"),
        }
        self._start_scheduler_thread(settings, scheduled)
        self._logger.info(
            "Scheduled time-lapse restored: %s (start=%s local time).",
            mission.get("mission_id"),
            scheduled.strftime("%Y-%m-%d %H:%M:%S"),
        )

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
                self._estimated_completion_monotonic = None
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
            still_capture_settings["exposure_time_seconds"] = selected_exposure
            mission = self._create_mission(
                mission_name if mission_name is not None else "still-capture",
                mission_type="still",
            )
            started_at = self._now_iso()
            started_monotonic = time.monotonic()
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
            except Exception:
                ended_at = self._now_iso()
                actual_duration = round(max(0.0, time.monotonic() - started_monotonic), 3)
                self._storage.update_active(
                    status="failed",
                    ended_at=ended_at,
                    actual_duration_seconds=actual_duration,
                )
                self._logger.exception("Still capture mission failed: %s", mission["mission_id"])
                raise

            actual_duration = round(max(0.0, time.monotonic() - started_monotonic), 3)
            self._storage.update_active(
                status="completed",
                ended_at=result["captured_at"],
                actual_duration_seconds=actual_duration,
                frame_capture_completed=True,
                frame_capture_completed_at=result["captured_at"],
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

    def _capture_frame(
        self,
        *,
        timelapse: bool,
        exposure_time_seconds: float = 0.0,
    ) -> dict[str, Any]:
        temporary, final_path, sequence = self._storage.allocate_image()
        try:
            self._camera.capture_file(
                temporary,
                timelapse=timelapse,
                exposure_time_seconds=exposure_time_seconds,
            )
            if not temporary.is_file() or temporary.stat().st_size == 0:
                raise CameraQError("capture_failed", "Camera produced an empty image.", 500)
            self._storage.commit_image(temporary, final_path)
        except Exception as exc:
            self._storage.discard_image(temporary)
            self._storage.record_error(str(exc))
            raise
        captured_at = self._now_iso()
        self._storage.update_active(frames_captured=sequence, last_frame_at=captured_at)
        return {
            "path": self._storage.display_path(final_path),
            "captured_at": captured_at,
            "frame_number": sequence,
        }

    def start_timelapse(
        self,
        *,
        mission_name: str | None,
        interval_seconds: Any = None,
        duration_hours: Any = None,
        duration_minutes: Any = None,
        duration_seconds: Any = None,
        frame_count: Any = None,
        exposure_time_seconds: Any = None,
        scheduled_start_at: Any = None,
    ) -> dict[str, Any]:
        with self._lock:
            if self._status["state"] in self.ACTIVE_STATES:
                raise StateConflictError(
                    "timelapse_already_active",
                    "A time-lapse mission is already scheduled or running.",
                )

            defaults = self._config.get().timelapse
            settings_values: dict[str, Any] = {
                "interval_seconds": defaults.interval_seconds
                if interval_seconds is None
                else interval_seconds,
                "exposure_time_seconds": defaults.exposure_time_seconds
                if exposure_time_seconds is None
                else exposure_time_seconds,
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
            settings = TimelapseConfig.from_dict(settings_values)
            validate_timelapse_timing(
                settings.interval_seconds,
                settings.exposure_time_seconds,
            )
            scheduled = self._parse_scheduled_start(scheduled_start_at, require_future=True)
            mission = self._create_mission(
                mission_name if mission_name is not None else "timelapse",
                mission_type="timelapse",
                timelapse_settings=settings,
            )
            self._stop_event.clear()
            self._schedule_wake.clear()
            self._ended_monotonic = None
            self._status = {
                "state": "scheduled" if scheduled else "running",
                "mission_id": mission["mission_id"],
                "frames_captured": 0,
                **self._settings_status(settings),
                "scheduled_start_at": scheduled.isoformat(timespec="seconds") if scheduled else None,
                "started_at": None,
                "last_frame_at": None,
                "estimated_completion_at": None,
                "destination": mission["storage_path"],
                "error": None,
                "frame_capture_completed": False,
                "preview_video_state": "awaiting_capture",
                "preview_video_filename": StorageService.PREVIEW_VIDEO_FILENAME,
                "preview_video_path": (
                    f"images/{StorageService.PREVIEW_VIDEO_FILENAME}"
                ),
                "preview_video_error": None,
            }

            if scheduled is not None:
                self._storage.update_active(
                    status="scheduled",
                    scheduled_start_at=self._status["scheduled_start_at"],
                    capture_settings=settings.to_dict(),
                    requested_duration_seconds=settings.duration_seconds,
                    requested_duration_hours=settings.duration_hours,
                    requested_duration_minutes=settings.duration_minutes,
                    requested_frame_count=settings.frame_count,
                    calculated_requested_frame_count=settings.frame_count,
                )
                self._start_scheduler_thread(settings, scheduled)
                self._logger.info(
                    "Time-lapse scheduled for %s.",
                    self._format_local_event_time(scheduled),
                )
                return self.status()

            if not self._begin_running_locked(settings):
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
                settings.frame_count,
                settings.interval_seconds,
                settings.exposure_time_seconds,
            )
            return self.status()

    def _start_scheduler_thread(
        self, settings: TimelapseConfig, scheduled: datetime
    ) -> None:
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
                if self._status["state"] != "scheduled":
                    return
            remaining = (scheduled - self._now()).total_seconds()
            if remaining <= 0:
                break
            self._schedule_wake.wait(min(remaining, self._scheduler_poll_seconds))
            self._schedule_wake.clear()

        with self._lock:
            if self._shutdown_event.is_set() or self._status["state"] != "scheduled":
                return
            if not self._begin_running_locked(settings):
                return
            actual_start = self._status["started_at"]
        self._logger.info(
            "Scheduled time-lapse started at %s.",
            self._format_local_event_time(datetime.fromisoformat(actual_start)),
        )
        self._run_timelapse(settings)

    def _begin_running_locked(self, settings: TimelapseConfig) -> bool:
        started = self._now()
        capture_span = settings.capture_span_seconds
        camera_started = False
        self._preview_video.suspend_for_capture()
        try:
            self._camera.begin_timelapse(settings.exposure_time_seconds)
            camera_started = True
            self._started_monotonic = time.monotonic()
            self._estimated_completion_monotonic = (
                self._started_monotonic + capture_span
            )
            self._status.update(
                state="running",
                started_at=started.isoformat(timespec="seconds"),
                estimated_completion_at=(
                    started + timedelta(seconds=capture_span)
                ).isoformat(timespec="seconds"),
                error=None,
            )
            self._storage.update_active(
                status="running",
                capture_settings=settings.to_dict(),
                started_at=self._status["started_at"],
                requested_duration_seconds=settings.duration_seconds,
                requested_duration_hours=settings.duration_hours,
                requested_duration_minutes=settings.duration_minutes,
                requested_frame_count=settings.frame_count,
                calculated_requested_frame_count=settings.frame_count,
            )
            return True
        except Exception as exc:
            if camera_started:
                self._camera.end_timelapse(failed=True)
            ended_at = self._now_iso()
            self._ended_monotonic = time.monotonic()
            self._estimated_completion_monotonic = None
            self._status.update(
                state="failed",
                started_at=None,
                estimated_completion_at=None,
                error=str(exc),
            )
            self._storage.record_error(str(exc))
            self._storage.update_active(status="failed", started_at=None, ended_at=ended_at)
            self._logger.exception(
                "Time-lapse mission failed to start: %s", self._status["mission_id"]
            )
            self._preview_video.resume_after_capture()
            return False

    def _run_timelapse(self, settings: TimelapseConfig) -> None:
        failed = False
        terminal_state = "completed"
        try:
            target = self._started_monotonic or time.monotonic()
            for _ in range(settings.frame_count):
                delay = max(0.0, target - time.monotonic())
                if self._stop_event.wait(delay):
                    terminal_state = "cancelled"
                    break
                result = self._capture_frame(timelapse=True)
                with self._lock:
                    self._status["frames_captured"] += 1
                    self._status["last_frame_at"] = result["captured_at"]
                self._logger.info("Time-lapse frame captured: %s", result["path"])
                target += settings.interval_seconds
            if self._stop_event.is_set() and terminal_state != "completed":
                terminal_state = "cancelled"
        except Exception as exc:
            failed = True
            terminal_state = "failed"
            with self._lock:
                self._status["error"] = str(exc)
            self._storage.record_error(str(exc))
            self._logger.exception("Time-lapse failed: %s", exc)
        finally:
            self._camera.end_timelapse(failed=failed)
            ended_at = self._now_iso()
            ended_monotonic = time.monotonic()
            actual_duration = (
                None
                if self._started_monotonic is None
                else round(max(0.0, ended_monotonic - self._started_monotonic), 3)
            )
            cancelled_at = ended_at if terminal_state == "cancelled" else None
            try:
                if terminal_state == "completed":
                    self._storage.update_active(
                        status="generating_preview",
                        ended_at=None,
                        cancelled_at=None,
                        actual_duration_seconds=actual_duration,
                        frame_capture_completed=True,
                        frame_capture_completed_at=ended_at,
                        preview_video_state="queued",
                        preview_video_filename=StorageService.PREVIEW_VIDEO_FILENAME,
                        preview_video_path=(
                            f"images/{StorageService.PREVIEW_VIDEO_FILENAME}"
                        ),
                        preview_video_error=None,
                    )
                else:
                    self._storage.update_active(
                        status=terminal_state,
                        ended_at=ended_at,
                        cancelled_at=cancelled_at,
                        actual_duration_seconds=actual_duration,
                        frame_capture_completed=False,
                    )
                with self._lock:
                    self._ended_monotonic = ended_monotonic
                    self._estimated_completion_monotonic = None
                    self._status["state"] = (
                        "generating_preview"
                        if terminal_state == "completed"
                        else terminal_state
                    )
                    self._status["estimated_completion_at"] = None
                    self._status["frame_capture_completed"] = (
                        terminal_state == "completed"
                    )
                    self._status["preview_video_state"] = (
                        "queued"
                        if terminal_state == "completed"
                        else self._status.get("preview_video_state")
                    )
                    frames = self._status["frames_captured"]
                    mission_id = self._status["mission_id"]
            finally:
                self._preview_video.resume_after_capture()
            ended = datetime.fromisoformat(ended_at)
            if terminal_state == "completed":
                self._logger.info(
                    "Time-lapse frame capture completed at %s after %s frames; preview generation queued. Mission: %s.",
                    self._format_local_event_time(ended),
                    frames,
                    mission_id,
                )
                self._preview_video.enqueue(mission_id)
            elif terminal_state == "cancelled":
                self._logger.info(
                    "Running time-lapse stopped at %s after %s frames. Mission: %s.",
                    self._format_local_event_time(ended),
                    frames,
                    mission_id,
                )
            else:
                self._logger.error(
                    "Time-lapse failed at %s after %s frames. Mission: %s.",
                    self._format_local_event_time(ended),
                    frames,
                    mission_id,
                )

    def stop_timelapse(self) -> dict[str, Any]:
        with self._lock:
            if self._status["state"] == "scheduled":
                cancelled_at = self._now_iso()
                self._status.update(state="cancelled", estimated_completion_at=None)
                self._storage.update_active(
                    status="cancelled",
                    ended_at=cancelled_at,
                    cancelled_at=cancelled_at,
                    actual_duration_seconds=None,
                )
                self._schedule_wake.set()
                self._logger.info("Scheduled time-lapse canceled before start.")
            elif self._status["state"] == "running":
                self._status["state"] = "stopping"
                self._stop_event.set()
                self._logger.info("Time-lapse stop requested.")
            return self.status()

    def status(self) -> dict[str, Any]:
        with self._lock:
            result = dict(self._status)
            if self._started_monotonic is None:
                elapsed = 0.0
            else:
                end = self._ended_monotonic or time.monotonic()
                elapsed = max(0.0, end - self._started_monotonic)
            result["elapsed_seconds"] = round(elapsed, 1)
            if result["state"] in {"running", "stopping"}:
                expected = self._estimated_completion_monotonic
                scheduled_remaining = (
                    0.0 if expected is None else max(0.0, expected - time.monotonic())
                )
                frames_remaining = max(
                    0, result["total_frames"] - result["frames_captured"]
                )
                frame_based_remaining = frames_remaining * result["interval_seconds"]
                remaining = min(scheduled_remaining, frame_based_remaining)
                result["remaining_seconds"] = round(remaining, 1)
            elif result["state"] in {"generating_preview", "completed"}:
                result["remaining_seconds"] = 0.0
            else:
                result["remaining_seconds"] = None
            if result["state"] == "scheduled" and result["scheduled_start_at"]:
                scheduled = datetime.fromisoformat(result["scheduled_start_at"])
                result["starts_in_seconds"] = round(
                    max(0.0, (scheduled - self._now()).total_seconds()), 1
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
            now = self._now()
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
            if self._status["state"] in {"running", "stopping"}:
                self._stop_event.set()
        thread = self._thread
        if thread and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=5)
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
            self._status.update(
                state=(
                    "completed"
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
                error=None,
            )
