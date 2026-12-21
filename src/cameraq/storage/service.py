from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import threading
import unicodedata
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from PIL import Image

from cameraq.config import ConfigService
from cameraq.errors import CameraQError
from cameraq.storage.library import MISSION_ID, MissionLibrary, PROTECTED_MISSION, deletion_hold


class StorageService:
    CAPTURE_STATUSES = {"active", "scheduled", "running", "recovering_camera"}
    RESTORABLE_STATUSES = CAPTURE_STATUSES | {"stopping", "generating_preview"}
    PREVIEW_VIDEO_FILENAME = "preview_1080p.mp4"

    def __init__(self, config: ConfigService, logger: Any) -> None:
        self._config = config
        self._logger = logger
        self._lock = threading.RLock()
        self._root = config.resolved_storage_path()
        self.library = MissionLibrary(self)
        self._active_path: Path | None = None
        self._active_metadata: dict[str, Any] | None = None
        self._initialization_error: str | None = None
        self._last_warning: bool | None = None
        try:
            self._root.mkdir(parents=True, exist_ok=True)
            self._load_active_mission()
        except OSError as exc:
            self._initialization_error = str(exc)
            self._logger.exception("Storage initialization failed for %s: %s", self._root, exc)

    def _load_active_mission(self) -> None:
        candidates: list[tuple[float, Path, dict[str, Any]]] = []
        try:
            metadata_paths = list(self._root.glob("*/mission.json"))
        except OSError as exc:
            self._logger.warning("Stored missions could not be inspected: %s", exc)
            return
        for metadata_path in metadata_paths:
            try:
                metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
                if not isinstance(metadata, dict):
                    raise ValueError("mission metadata is not an object")
                if metadata.get("status") not in self.RESTORABLE_STATUSES:
                    continue
                candidates.append((metadata_path.stat().st_mtime, metadata_path.parent, metadata))
            except (OSError, json.JSONDecodeError, ValueError) as exc:
                self._logger.warning("Mission metadata could not be read from %s: %s", metadata_path, exc)
        if not candidates:
            return
        _modified, mission_path, metadata = max(candidates, key=lambda candidate: candidate[0])
        self._active_path = mission_path
        self._active_metadata = metadata
        self._logger.info(
            "Active mission restored from storage: %s (status=%s).",
            metadata.get("mission_id"),
            metadata.get("status"),
        )

    @property
    def root(self) -> Path:
        return self._root

    def display_path(self, path: Path) -> str:
        try:
            return str(path.resolve().relative_to(self._config.project_root))
        except ValueError:
            return str(path.resolve())

    def _require_available(self) -> None:
        if self._initialization_error:
            raise CameraQError(
                "storage_unavailable",
                f"Storage is unavailable: {self._initialization_error}",
                503,
            )

    @staticmethod
    def _slug(value: str | None) -> str:
        normalized = unicodedata.normalize("NFKD", value or "mission").encode("ascii", "ignore").decode()
        slug = re.sub(r"[^a-zA-Z0-9]+", "-", normalized).strip("-").lower()
        return (slug[:48].rstrip("-") or "mission")

    def status(self) -> dict[str, Any]:
        selected = self._root
        while not selected.exists() and selected != selected.parent:
            selected = selected.parent
        try:
            usage = shutil.disk_usage(selected)
            percent = (usage.used / usage.total * 100) if usage.total else 0.0
            threshold = self._config.get().low_storage_warning_threshold_bytes
            warning = usage.free < threshold
            with self._lock:
                if warning and self._last_warning is not True:
                    self._logger.warning(
                        "Low storage: %s bytes free is below the %s byte threshold.",
                        usage.free,
                        threshold,
                    )
                elif not warning and self._last_warning is True:
                    self._logger.info("Storage warning cleared: %s bytes free.", usage.free)
                self._last_warning = warning
            return {
                "supported": True,
                "path": self.display_path(self._root),
                "total_bytes": usage.total,
                "used_bytes": usage.used,
                "free_bytes": usage.free,
                "percent_used": round(percent, 1),
                "warning": warning,
                "warning_threshold_bytes": threshold,
                "error": self._initialization_error,
            }
        except OSError as exc:
            return {
                "supported": False,
                "path": self.display_path(self._root),
                "total_bytes": None,
                "used_bytes": None,
                "free_bytes": None,
                "percent_used": None,
                "warning": True,
                "warning_threshold_bytes": self._config.get().low_storage_warning_threshold_bytes,
                "error": str(exc),
            }

    def create_mission(
        self,
        name: str | None,
        *,
        mission_type: str = "manual",
        camera: Mapping[str, Any],
        image_settings: Mapping[str, Any],
        orientation: Mapping[str, Any],
        capture_settings: Mapping[str, Any],
    ) -> dict[str, Any]:
        self._require_available()
        if name is not None and not isinstance(name, str):
            raise CameraQError("invalid_mission_name", "Mission name must be a string.", 400)
        clean_name = (name or "mission").strip()
        if len(clean_name) > 100:
            raise CameraQError("invalid_mission_name", "Mission name must be 100 characters or fewer.", 400)

        timestamp = datetime.now().astimezone()
        prefix = f"{timestamp:%Y-%m-%d_%H%M%S}_{self._slug(clean_name)}"
        with self._lock:
            for suffix in range(1, 10000):
                mission_id = prefix if suffix == 1 else f"{prefix}-{suffix}"
                mission_path = self._root / mission_id
                try:
                    mission_path.mkdir(parents=False, exist_ok=False)
                    break
                except FileExistsError:
                    continue
                except OSError as exc:
                    raise CameraQError("storage_unavailable", f"Unable to create mission: {exc}", 503) from exc
            else:
                raise CameraQError("mission_conflict", "Unable to allocate a unique mission folder.", 409)

            (mission_path / "images").mkdir()
            (mission_path / "logs").mkdir()
            now = timestamp.isoformat(timespec="seconds")
            if self._active_metadata is not None and self._active_metadata.get("status") in self.CAPTURE_STATUSES:
                previous_id = self._active_metadata["mission_id"]
                self._active_metadata.update(
                    status="cancelled",
                    ended_at=now,
                    cancelled_at=now,
                    final_mission_state="cancelled",
                    updated_at=now,
                )
                self._write_metadata_locked()
                self._logger.info("Mission cancelled because it was superseded: %s", previous_id)
            metadata: dict[str, Any] = {
                "schema_version": 8,
                "mission_id": mission_id,
                "name": clean_name or "mission",
                "mission_type": mission_type,
                "created_at": now,
                "updated_at": now,
                "started_at": None,
                "actual_start_at": None,
                "ended_at": None,
                "actual_completed_at": None,
                "status": "active",
                "scheduled_start_at": None,
                "stop_at": None,
                "requested_duration_seconds": None,
                "requested_duration_hours": None,
                "requested_duration_minutes": None,
                "capture_span_seconds": None,
                "actual_duration_seconds": None,
                "capture_interval_seconds": None,
                "exposure_time_seconds": None,
                "exposure_changes": [],
                "resolution": camera.get("resolution")
                or {
                    "width": image_settings.get("width"),
                    "height": image_settings.get("height"),
                },
                "requested_frame_count": None,
                "calculated_requested_frame_count": None,
                "estimated_frames": None,
                "frame_count": 0,
                "captured_frames": 0,
                "skipped_capture_slots": 0,
                "next_capture_slot_index": 0,
                "output_frame_rate": None,
                "estimated_video_duration_seconds": None,
                "cancelled_at": None,
                "final_mission_state": None,
                "terminal_mission_state": None,
                "completion_reason": None,
                "completed_early": False,
                "user_stopped": False,
                "capture_finalized_at": None,
                "cancellation_requested_at": None,
                "stop_requested_at": None,
                "frame_capture_completed": False,
                "frame_capture_completed_at": None,
                "capture_ended_at": None,
                "failure_at": None,
                "completed_frame_count": 0,
                "expected_frame_estimate": None,
                "capture_failures": [],
                "consecutive_capture_failures": 0,
                "recovery_attempt_count": 0,
                "recovery_started_at": None,
                "recovery_completed_at": None,
                "recovery_attempt_details": [],
                "last_successful_frame_at": None,
                "last_successful_frame_number": None,
                "failure_code": None,
                "failure_message": None,
                "partial_preview": False,
                "watchdog_triggered_at": None,
                "preview_video_state": (
                    "awaiting_capture" if mission_type == "timelapse" else "not_applicable"
                ),
                "preview_video_filename": (
                    self.PREVIEW_VIDEO_FILENAME if mission_type == "timelapse" else None
                ),
                "preview_video_path": (
                    f"images/{self.PREVIEW_VIDEO_FILENAME}"
                    if mission_type == "timelapse"
                    else None
                ),
                "preview_video_encoding_started_at": None,
                "preview_video_encoding_completed_at": None,
                "preview_video_error": None,
                "preview_generation_queued": False,
                "preview_generation_queued_at": None,
                "camera": dict(camera),
                "image_settings": dict(image_settings),
                "orientation": dict(orientation),
                "capture_settings": dict(capture_settings),
                "frames_captured": 0,
                "storage_path": self.display_path(mission_path),
                "errors": [],
            }
            self._active_path = mission_path
            self._active_metadata = metadata
            self._write_metadata_locked()
            self._logger.info(
                "Mission created: %s (type=%s, path=%s)",
                mission_id,
                mission_type,
                metadata["storage_path"],
            )
            return dict(metadata)

    def active(self) -> dict[str, Any] | None:
        with self._lock:
            return dict(self._active_metadata) if self._active_metadata else None

    def update_active(self, **values: Any) -> dict[str, Any]:
        with self._lock:
            if self._active_metadata is None:
                raise CameraQError("mission_unavailable", "No active mission exists.", 409)
            self._apply_metadata_values(self._active_metadata, values)
            self._write_metadata_locked()
            return dict(self._active_metadata)

    def record_error(self, message: str) -> None:
        with self._lock:
            if self._active_metadata is None:
                return
            errors = list(self._active_metadata.get("errors", []))
            errors.append(message)
            self._active_metadata["errors"] = errors[-100:]
            self._active_metadata["updated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
            self._write_metadata_locked()

    def mission(self, mission_id: str) -> dict[str, Any]:
        mission_path = self._mission_path(mission_id)
        try:
            metadata = json.loads((mission_path / "mission.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise CameraQError("mission_not_found", "Mission was not found.", 404) from exc
        if not isinstance(metadata, dict):
            raise CameraQError("mission_not_found", "Mission was not found.", 404)
        return metadata

    def update_mission(self, mission_id: str, **values: Any) -> dict[str, Any]:
        mission_path = self._mission_path(mission_id)
        with self._lock:
            try:
                metadata = json.loads(
                    (mission_path / "mission.json").read_text(encoding="utf-8")
                )
            except (OSError, json.JSONDecodeError) as exc:
                raise CameraQError("mission_not_found", "Mission was not found.", 404) from exc
            if not isinstance(metadata, dict):
                raise CameraQError("mission_not_found", "Mission was not found.", 404)
            self._apply_metadata_values(metadata, values)
            self._write_metadata_file(mission_path, metadata)
            if self._active_path == mission_path:
                self._active_metadata = metadata
            return dict(metadata)

    def record_mission_error(self, mission_id: str, message: str) -> dict[str, Any]:
        metadata = self.mission(mission_id)
        errors = list(metadata.get("errors", []))
        errors.append(message)
        return self.update_mission(mission_id, errors=errors[-100:])

    def preview_video_path(self, mission_id: str) -> Path:
        metadata = self.mission(mission_id)
        if metadata.get("mission_type") != "timelapse":
            raise CameraQError("media_not_found", "Media was not found.", 404)
        relative_path = metadata.get("preview_video_path") or (
            f"images/{self.PREVIEW_VIDEO_FILENAME}"
        )
        if (
            not isinstance(relative_path, str)
            or Path(relative_path).as_posix() != relative_path
            or Path(relative_path).is_absolute()
            or ".." in Path(relative_path).parts
        ):
            raise CameraQError("media_not_found", "Media was not found.", 404)
        mission_path = self._mission_path(mission_id)
        selected = (mission_path / relative_path).resolve()
        try:
            selected.relative_to(mission_path.resolve())
        except ValueError as exc:
            raise CameraQError("media_not_found", "Media was not found.", 404) from exc
        return selected

    def uhd_sources(self, mission_id: str) -> tuple[Path, int]:
        folder = self._root / mission_id
        images = folder / "images"
        if (not MISSION_ID.fullmatch(mission_id) or folder.is_symlink()
                or (folder / "mission.json").is_symlink() or images.is_symlink()):
            raise CameraQError("unsafe_mission", "Invalid mission path.", 409)
        metadata = self.mission(mission_id)
        if (metadata.get("mission_id", mission_id) != mission_id
                or metadata.get("mission_type") != "timelapse" or metadata.get("status") != "completed"
                or metadata.get("preview_video_state") in {"queued", "processing"}):
            raise CameraQError("mission_busy", "4K requires a completed time-lapse.", 409)
        files = sorted(images.glob("frame_*.jpg"))
        expected = metadata.get("captured_frames", metadata.get("frames_captured", metadata.get("frame_count", len(files))))
        if not files or len(files) != expected or any(
            f.name != f"frame_{i:06d}.jpg" or f.is_symlink() or not f.is_file() or not f.stat().st_size
            for i, f in enumerate(files, 1)
        ):
            raise CameraQError("invalid_sequence", "Missing or incomplete original JPEG sequence.", 409)
        return images, len(files)

    def interrupted_preview_missions(self) -> list[dict[str, Any]]:
        missions: list[dict[str, Any]] = []
        for metadata_path in self._root.glob("*/mission.json"):
            try:
                metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
                preview_state = metadata.get("preview_video_state")
                if (metadata.get("status") == "completed"
                        and metadata.get("uhd_state") in {"pending", "queued", "processing"}):
                    interrupted.append(metadata)
                elif metadata.get("status") == "generating_preview" or preview_state in {
                    "queued",
                    "processing",
                }:
                    missions.append(metadata)
            except (OSError, json.JSONDecodeError, ValueError) as exc:
                self._logger.warning(
                    "Preview mission metadata could not be read from %s: %s",
                    metadata_path,
                    exc,
                )
        return missions

    def allocate_image(self) -> tuple[Path, Path, int]:
        self._require_available()
        with self._lock:
            if self._active_path is None:
                raise CameraQError("mission_unavailable", "No active mission exists.", 409)
            if self._active_metadata.get("status") not in self.CAPTURE_STATUSES:
                raise CameraQError(
                    "mission_closed",
                    "Captured media cannot be added to a completed, cancelled, or failed mission.",
                    409,
                )
            images = self._active_path / "images"
            sequence = int(self._active_metadata.get("frames_captured", 0)) + 1
            while True:
                final_path = images / f"frame_{sequence:06d}.jpg"
                if not final_path.exists():
                    break
                sequence += 1
            temporary_path = images / f".{final_path.name}.{uuid.uuid4().hex}.tmp"
            return temporary_path, final_path, sequence

    def commit_image(self, temporary_path: Path, final_path: Path) -> None:
        with self._lock:
            if final_path.exists():
                raise CameraQError("media_conflict", f"Media path already exists: {final_path}", 409)
            os.replace(temporary_path, final_path)

    @staticmethod
    def discard_image(temporary_path: Path) -> None:
        try:
            temporary_path.unlink()
        except FileNotFoundError:
            pass

    def list_captures(self) -> list[dict[str, Any]]:
        self._require_available()
        captures: list[dict[str, Any]] = []
        for metadata_path in self._root.glob("*/mission.json"):
            try:
                metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
                if metadata.get("mission_type") != "still":
                    continue
                images_path = metadata_path.parent / "images"
                for image_path in images_path.glob("*.jpg"):
                    stat = image_path.stat()
                    with Image.open(image_path) as image:
                        width, height = image.size
                    captured_at = metadata.get("last_frame_at") or datetime.fromtimestamp(
                        stat.st_mtime
                    ).astimezone().isoformat(timespec="seconds")
                    exposure_time_seconds = metadata.get("exposure_time_seconds")
                    if exposure_time_seconds is None:
                        capture_settings = metadata.get("capture_settings")
                        if isinstance(capture_settings, Mapping):
                            exposure_time_seconds = capture_settings.get(
                                "exposure_time_seconds"
                            )
                    captures.append(
                        {
                            "mission_id": metadata.get("mission_id", metadata_path.parent.name),
                            "filename": image_path.name,
                            "media_type": "still",
                            "title": "Still Capture",
                            "captured_at": captured_at,
                            "exposure_time_seconds": exposure_time_seconds,
                            "resolution": {"width": width, "height": height},
                            "size_bytes": stat.st_size,
                            "_modified_ns": stat.st_mtime_ns,
                        }
                    )
            except (OSError, json.JSONDecodeError, ValueError) as exc:
                self._logger.warning("Capture library entry could not be read from %s: %s", metadata_path, exc)

        def sort_key(item: dict[str, Any]) -> tuple[float, int]:
            try:
                captured = datetime.fromisoformat(item["captured_at"]).timestamp()
            except (TypeError, ValueError):
                captured = 0.0
            return captured, item["_modified_ns"]

        captures.sort(key=sort_key, reverse=True)
        for capture in captures:
            capture.pop("_modified_ns", None)
        return captures

    def list_media(self) -> list[dict[str, Any]]:
        media = self.list_captures()
        for metadata_path in self._root.glob("*/mission.json"):
            try:
                metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
                if (
                    metadata.get("mission_type") != "timelapse"
                    or metadata.get("preview_video_state") != "completed"
                ):
                    continue
                mission_id = metadata.get("mission_id", metadata_path.parent.name)
                video_path = self.preview_video_path(mission_id)
                if not video_path.is_file():
                    continue
                stat = video_path.stat()
                created_at = (
                    metadata.get("preview_video_encoding_completed_at")
                    or metadata.get("frame_capture_completed_at")
                    or metadata.get("ended_at")
                    or datetime.fromtimestamp(stat.st_mtime)
                    .astimezone()
                    .isoformat(timespec="seconds")
                )
                media.append(
                    {
                        "mission_id": mission_id,
                        "filename": video_path.name,
                        "media_type": "video",
                        "title": (
                            "Partial Timelapse Preview"
                            if metadata.get("partial_preview")
                            else "Timelapse Preview · Stopped Early"
                            if metadata.get("completed_early")
                            else "Timelapse Preview"
                        ),
                        "captured_at": created_at,
                        "created_at": created_at,
                        "resolution": {"width": 1920, "height": 1080},
                        "size_bytes": stat.st_size,
                        "partial_preview": bool(metadata.get("partial_preview")),
                        "completed_early": bool(metadata.get("completed_early")),
                        "completion_reason": metadata.get("completion_reason"),
                        "mission_state": (
                            metadata.get("terminal_mission_state")
                            or metadata.get("final_mission_state")
                            or metadata.get("status")
                        ),
                        "_modified_ns": stat.st_mtime_ns,
                    }
                )
            except (OSError, json.JSONDecodeError, ValueError, CameraQError) as exc:
                self._logger.warning(
                    "Video library entry could not be read from %s: %s",
                    metadata_path,
                    exc,
                )

        def sort_key(item: dict[str, Any]) -> tuple[float, int]:
            try:
                captured = datetime.fromisoformat(item["captured_at"]).timestamp()
            except (TypeError, ValueError):
                captured = 0.0
            return captured, item.get("_modified_ns", 0)

        media.sort(key=sort_key, reverse=True)
        for item in media:
            item.pop("_modified_ns", None)
        return media

    def capture_path(self, mission_id: str, filename: str) -> Path:
        if not mission_id or Path(mission_id).name != mission_id:
            raise CameraQError("capture_not_found", "Capture was not found.", 404)
        if not filename or Path(filename).name != filename or not filename.lower().endswith(".jpg"):
            raise CameraQError("capture_not_found", "Capture was not found.", 404)
        mission_path = self._root / mission_id
        metadata_path = mission_path / "mission.json"
        image_path = mission_path / "images" / filename
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise CameraQError("capture_not_found", "Capture was not found.", 404) from exc
        if metadata.get("mission_type") != "still" or not image_path.is_file():
            raise CameraQError("capture_not_found", "Capture was not found.", 404)
        return image_path

    def video_path(self, mission_id: str, filename: str) -> Path:
        if (
            not filename
            or Path(filename).name != filename
            or filename != self.PREVIEW_VIDEO_FILENAME
        ):
            raise CameraQError("media_not_found", "Media was not found.", 404)
        metadata = self.mission(mission_id)
        video_path = self.preview_video_path(mission_id)
        if (
            metadata.get("mission_type") != "timelapse"
            or metadata.get("preview_video_state") != "completed"
            or metadata.get("preview_video_filename", self.PREVIEW_VIDEO_FILENAME)
            != filename
            or not video_path.is_file()
        ):
            raise CameraQError("media_not_found", "Media was not found.", 404)
        return video_path

    def delete_mission(self, mission_id: str) -> dict[str, Any]:
        self._require_available()
        if not MISSION_ID.fullmatch(mission_id):
            raise CameraQError("mission_not_found", "Mission was not found.", 404)
        if mission_id == PROTECTED_MISSION:
            raise CameraQError("mission_protected", deletion_hold(mission_id, {}), 409)
        with self._lock:
            mission = self._root / mission_id
            metadata_path = mission / "mission.json"
            if mission.is_symlink() or metadata_path.is_symlink():
                raise CameraQError("unsafe_mission", "Mission contains an unsafe storage path.", 409)
            metadata = self.mission(mission_id)
            if metadata.get("mission_type") != "timelapse" or metadata.get("mission_id", mission_id) != mission_id:
                raise CameraQError("mission_not_found", "Time-lapse mission was not found.", 404)
            hold = deletion_hold(mission_id, metadata)
            if hold:
                raise CameraQError("mission_busy", hold, 409)
            if not shutil.rmtree.avoids_symlink_attacks:
                raise CameraQError("mission_delete_unavailable", "Safe mission removal is unavailable.", 503)
            staged = f".deleting-{mission_id}-{uuid.uuid4().hex[:8]}"
            detached = False
            try:
                root_fd = os.open(self._root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                try:
                    device = os.fstat(root_fd).st_dev
                    paths = [mission]
                    for path in paths:
                        stat = path.lstat()
                        if path.is_symlink() or stat.st_dev != device or os.path.ismount(path):
                            raise CameraQError("unsafe_mission", "Mission contains a link or mounted path.", 409)
                        if path.is_dir():
                            paths.extend(path.iterdir())
                    os.rename(mission_id, staged, src_dir_fd=root_fd, dst_dir_fd=root_fd)
                    detached = True
                    if self._active_path == mission:
                        self._active_path = self._active_metadata = None
                    shutil.rmtree(staged, dir_fd=root_fd)
                finally:
                    os.close(root_fd)
            except OSError as error:
                self._logger.exception("Mission deletion failed: %s (staged=%s)", mission_id, detached)
                reason = (f"Mission was removed from the Library, but some files may remain in {staged}."
                          if detached else "Mission could not be removed.")
                raise CameraQError("mission_delete_failed", reason, 500) from error
            finally:
                if detached:
                    self.library.invalidate(mission_id)
        self._logger.info("Time-lapse mission deleted: %s", mission_id)
        return {"mission_id": mission_id, "deleted": True}

    def delete_capture(self, mission_id: str, filename: str) -> dict[str, Any]:
        image_path = self.capture_path(mission_id, filename)
        metadata_path = image_path.parents[1] / "mission.json"
        with self._lock:
            try:
                image_path.unlink()
                metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
                remaining = len(list((metadata_path.parent / "images").glob("*.jpg")))
                now = datetime.now().astimezone().isoformat(timespec="seconds")
                metadata.update(
                    frames_captured=remaining,
                    captured_frames=remaining,
                    frame_count=remaining,
                    media_deleted_at=now,
                    updated_at=now,
                )
                self._write_metadata_file(metadata_path.parent, metadata)
                if self._active_path == metadata_path.parent:
                    self._active_metadata = metadata
            except OSError as exc:
                raise CameraQError("capture_delete_failed", f"Capture could not be deleted: {exc}", 500) from exc
        self._logger.info("Capture deleted from library: %s/%s", mission_id, filename)
        return {"mission_id": mission_id, "filename": filename, "deleted": True}

    def _write_metadata_locked(self) -> None:
        if self._active_path is None or self._active_metadata is None:
            return
        self._write_metadata_file(self._active_path, self._active_metadata)

    def _mission_path(self, mission_id: str) -> Path:
        if not mission_id or Path(mission_id).name != mission_id:
            raise CameraQError("mission_not_found", "Mission was not found.", 404)
        mission_path = self._root / mission_id
        if not mission_path.is_dir() or not (mission_path / "mission.json").is_file():
            raise CameraQError("mission_not_found", "Mission was not found.", 404)
        try:
            mission_path.resolve().relative_to(self._root.resolve())
        except ValueError as exc:
            raise CameraQError("mission_not_found", "Mission was not found.", 404) from exc
        return mission_path

    @staticmethod
    def _apply_metadata_values(metadata: dict[str, Any], values: Mapping[str, Any]) -> None:
        metadata.update(values)
        if "frames_captured" in values:
            metadata["frame_count"] = values["frames_captured"]
            metadata["captured_frames"] = values["frames_captured"]
        elif "captured_frames" in values:
            metadata["frames_captured"] = values["captured_frames"]
            metadata["frame_count"] = values["captured_frames"]
        if "actual_start_at" in values:
            metadata["started_at"] = values["actual_start_at"]
        elif "started_at" in values and not metadata.get("actual_start_at"):
            metadata["actual_start_at"] = values["started_at"]
        if "actual_completed_at" in values and values["actual_completed_at"] is not None:
            metadata["capture_ended_at"] = values["actual_completed_at"]
        if "capture_settings" in values:
            capture_settings = values["capture_settings"]
            metadata["capture_interval_seconds"] = capture_settings.get("interval_seconds")
            metadata["exposure_time_seconds"] = capture_settings.get(
                "exposure_time_seconds"
            )
            metadata["requested_frame_count"] = capture_settings.get(
                "estimated_frames",
                capture_settings.get(
                    "calculated_frame_count", capture_settings.get("frame_count")
                ),
            )
            metadata["calculated_requested_frame_count"] = metadata[
                "requested_frame_count"
            ]
            metadata["estimated_frames"] = metadata["requested_frame_count"]
            metadata["requested_duration_seconds"] = capture_settings.get(
                "duration_seconds", capture_settings.get("requested_duration_seconds")
            )
            metadata["requested_duration_hours"] = capture_settings.get("duration_hours")
            metadata["requested_duration_minutes"] = capture_settings.get(
                "duration_minutes"
            )
            metadata["output_frame_rate"] = capture_settings.get("output_frame_rate")
            metadata["capture_span_seconds"] = capture_settings.get(
                "capture_span_seconds"
            )
            metadata["estimated_video_duration_seconds"] = capture_settings.get(
                "estimated_video_duration_seconds"
            )
        if "status" in values:
            status = values["status"]
            terminal_state = (
                status if status in {"completed", "cancelled", "failed"} else None
            )
            metadata["final_mission_state"] = terminal_state
            metadata["terminal_mission_state"] = terminal_state
        metadata["updated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")

    @staticmethod
    def _write_metadata_file(mission_path: Path, metadata: Mapping[str, Any]) -> None:
        target = mission_path / "mission.json"
        descriptor, temporary = tempfile.mkstemp(prefix=".mission.", suffix=".tmp", dir=mission_path)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(metadata, handle, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, target)
        except Exception:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
            raise
