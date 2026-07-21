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


class StorageService:
    CAPTURE_STATUSES = {"active", "scheduled", "running"}

    def __init__(self, config: ConfigService, logger: Any) -> None:
        self._config = config
        self._logger = logger
        self._lock = threading.RLock()
        self._root = config.resolved_storage_path()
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
                if metadata.get("status") not in self.CAPTURE_STATUSES:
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
                "schema_version": 3,
                "mission_id": mission_id,
                "name": clean_name or "mission",
                "mission_type": mission_type,
                "created_at": now,
                "updated_at": now,
                "started_at": None,
                "ended_at": None,
                "status": "active",
                "scheduled_start_at": None,
                "requested_duration_seconds": None,
                "requested_duration_hours": None,
                "requested_duration_minutes": None,
                "capture_span_seconds": None,
                "actual_duration_seconds": None,
                "capture_interval_seconds": None,
                "exposure_time_seconds": None,
                "resolution": camera.get("resolution")
                or {
                    "width": image_settings.get("width"),
                    "height": image_settings.get("height"),
                },
                "requested_frame_count": None,
                "calculated_requested_frame_count": None,
                "frame_count": 0,
                "output_frame_rate": None,
                "estimated_video_duration_seconds": None,
                "cancelled_at": None,
                "final_mission_state": None,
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
            self._active_metadata.update(values)
            if "frames_captured" in values:
                self._active_metadata["frame_count"] = values["frames_captured"]
            if "capture_settings" in values:
                capture_settings = values["capture_settings"]
                self._active_metadata["capture_interval_seconds"] = capture_settings.get(
                    "interval_seconds"
                )
                self._active_metadata["exposure_time_seconds"] = capture_settings.get(
                    "exposure_time_seconds"
                )
                self._active_metadata["requested_frame_count"] = capture_settings.get(
                    "calculated_frame_count", capture_settings.get("frame_count")
                )
                self._active_metadata["calculated_requested_frame_count"] = (
                    self._active_metadata["requested_frame_count"]
                )
                self._active_metadata["requested_duration_seconds"] = capture_settings.get(
                    "duration_seconds", capture_settings.get("requested_duration_seconds")
                )
                self._active_metadata["requested_duration_hours"] = capture_settings.get(
                    "duration_hours"
                )
                self._active_metadata["requested_duration_minutes"] = capture_settings.get(
                    "duration_minutes"
                )
                self._active_metadata["output_frame_rate"] = capture_settings.get(
                    "output_frame_rate"
                )
                self._active_metadata["capture_span_seconds"] = capture_settings.get(
                    "capture_span_seconds"
                )
                self._active_metadata["estimated_video_duration_seconds"] = (
                    capture_settings.get("estimated_video_duration_seconds")
                )
            if "status" in values:
                status = values["status"]
                self._active_metadata["final_mission_state"] = (
                    status if status in {"completed", "cancelled", "failed"} else None
                )
            self._active_metadata["updated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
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
                    captures.append(
                        {
                            "mission_id": metadata.get("mission_id", metadata_path.parent.name),
                            "filename": image_path.name,
                            "captured_at": captured_at,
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
