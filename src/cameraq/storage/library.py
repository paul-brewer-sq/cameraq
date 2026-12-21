"""Mission catalog built from capture metadata and the media on disk."""
from __future__ import annotations

import io
import json
import math
import os
import re
import subprocess
import threading
import time
from datetime import datetime
from fractions import Fraction
from pathlib import Path
from typing import Any

from PIL import Image

from cameraq.errors import CameraQError

PROTECTED_MISSION = "2026-12-02_212850_timelapse"
MISSION_ID = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{6}_[A-Za-z0-9_-]+")
UHD_FILENAME = "viewing_4k.mp4"
TERMINAL = {"completed", "cancelled", "failed"}
PROCESSING = {"queued", "processing", "pending", "encoding"}


def number(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if math.isfinite(value) and value >= 0:
            return value
    return None


def elapsed(start: Any, stop: Any) -> float | None:
    try:
        return number((datetime.fromisoformat(stop) - datetime.fromisoformat(start)).total_seconds())
    except (ValueError, TypeError):
        return None


def deletion_hold(mission_id: str, metadata: dict[str, Any]) -> str | None:
    if mission_id == PROTECTED_MISSION:
        return "Protected for archive transfer. Operator release is required."
    if (metadata.get("status") not in TERMINAL
            or metadata.get("preview_video_state") in PROCESSING
            or metadata.get("uhd_state") in PROCESSING):
        return "Mission is active, scheduled, processing, or has no confirmed terminal state."
    return None


def regular(path: Path) -> bool:
    return not path.is_symlink() and path.is_file()


def media_info(path: Path, *, count: bool = False) -> dict[str, Any]:
    try:
        output = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height,codec_name,avg_frame_rate,duration,nb_frames:format=duration",
             "-of", "json", str(path)],
            capture_output=True, check=True, timeout=5,
        )
        data = json.loads(output.stdout)
        video = data["streams"][0]
        duration = video.get("duration") or data.get("format", {}).get("duration")
        if duration in (None, "N/A"):
            duration = data.get("format", {}).get("duration")
        result = {
            "width": video.get("width"),
            "height": video.get("height"),
            "codec": video.get("codec_name"),
        }
        try:
            result["duration"] = number(float(duration))
        except (TypeError, ValueError):
            pass
        try:
            result["fps"] = number(float(Fraction(video["avg_frame_rate"])))
        except (ValueError, KeyError, ZeroDivisionError, TypeError):
            pass
        if count:
            try:
                result["frames"] = int(video.get("nb_frames", 0))
            except (ValueError, TypeError):
                result["frames"] = None
        return result
    except (OSError, ValueError, KeyError, IndexError, subprocess.SubprocessError):
        return {}


def valid_uhd(info: dict, frames: int) -> bool:
    return bool(
        frames > 0 and info.get("frames") == frames and info.get("codec") == "h264"
        and info.get("width") == 3840 and info.get("height") == 2160
        and info.get("fps") == 30 and abs((info.get("duration") or 0) - frames / 30) < 0.01
    )


def exposure_info(folder: Path, metadata: dict[str, Any], settings: dict[str, Any]):
    telemetry = folder / "logs" / "adaptive-exposure.jsonl"
    recorded_adaptive = not telemetry.parent.is_symlink() and regular(telemetry)
    values = []
    if recorded_adaptive:
        with telemetry.open(encoding="utf-8", errors="replace") as source:
            for line in source:
                try:
                    value = number(json.loads(line).get("actual_exposure_seconds"))
                    if value:
                        values.append(value)
                except (ValueError, AttributeError):
                    continue
    fixed = number(metadata.get("exposure_time_seconds", settings.get("exposure_time_seconds")))
    if fixed is None:
        fixed = number(settings.get("exposure_time_seconds"))
    changed = metadata.get("exposure_changes") or []
    override = any(isinstance(row, dict) and row.get("overrode_adaptive") for row in changed)
    if metadata.get("adaptive_exposure") or recorded_adaptive or override:
        mode = "Adaptive → Fixed" if override and fixed else "Adaptive → native Auto" if override else "Adaptive"
        return mode, fixed if override and fixed else None, [min(values), max(values)] if values else None
    if fixed == 0:
        return "Native Auto", None, None
    return ("Fixed" if fixed else None), fixed, None


class MissionLibrary:
    def __init__(self, storage):
        self._storage = storage
        self._lock = threading.Lock()
        self._entries = {}
        self._posters = {}

    def invalidate(self, mission_id):
        with self._lock:
            self._entries.pop(mission_id, None)
            self._posters.pop(mission_id, None)

    def _entry(self, folder: Path):
        metadata_path = folder / "mission.json"
        if folder.is_symlink() or not MISSION_ID.fullmatch(folder.name) or not regular(metadata_path):
            return None
        images = folder / "images"
        logs = folder / "logs"
        stamp = tuple(
            path.stat().st_mtime_ns if path.exists() and not path.is_symlink() else None
            for path in (folder, metadata_path, images, logs)
        )
        now = time.monotonic()
        saved = self._entries.get(folder.name)
        if saved and saved[0] == stamp and now - saved[1] < 300:
            return saved[2:]
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        if not isinstance(metadata, dict) or metadata.get("mission_type") != "timelapse":
            return None

        originals = []
        previews = []
        image_bytes = video_bytes = total = 0
        for parent, dirs, files in os.walk(folder):
            parent = Path(parent)
            dirs[:] = [name for name in dirs if not (parent / name).is_symlink()]
            for name in files:
                path = parent / name
                if not regular(path):
                    continue
                stat = path.stat()
                total += stat.st_size
                if path.suffix.lower() == ".mp4":
                    video_bytes += stat.st_size
                    if parent in (folder, images):
                        previews.append((path, stat.st_mtime_ns))
                if parent == images and path.suffix.lower() in {".jpg", ".jpeg"}:
                    image_bytes += stat.st_size
                    originals.append((path, stat.st_mtime))

        originals.sort()
        middle = originals[len(originals) // 2][0] if originals else None
        preview = uhd = None
        uhd_video = None
        video = {}
        recorded = metadata.get("captured_frames", metadata.get("frames_captured", metadata.get("frame_count")))
        count = recorded if type(recorded) is int and recorded > 0 else len(originals)
        if not deletion_hold_for_processing(metadata):
            preferred = folder / "images" / self._storage.PREVIEW_VIDEO_FILENAME
            candidates = sorted(previews, key=lambda row: (row[0] == preferred, row[1]), reverse=True)
            for candidate, _ in candidates:
                if candidate.name.startswith("."):
                    continue
                info = media_info(candidate, count=True)
                if candidate.name == UHD_FILENAME or (info.get("width"), info.get("height")) == (3840, 2160):
                    if valid_uhd(info, count) and (uhd is None or candidate.name == UHD_FILENAME):
                        uhd = candidate
                        uhd_video = dict(info, bytes=candidate.stat().st_size, filename=candidate.name)
                    continue
                if preview is None and (info or (candidate == preferred and metadata.get("preview_video_state") == "completed")):
                    info.pop("frames", None)
                    preview, video = candidate, info
        resolution = metadata.get("resolution")
        if middle and not (isinstance(resolution, dict) and resolution.get("width") and resolution.get("height")):
            try:
                with Image.open(middle) as image:
                    resolution = {"width": image.width, "height": image.height}
            except (OSError, ValueError):
                resolution = None
        start = metadata.get("actual_start_at") or metadata.get("started_at")
        stop = (metadata.get("capture_ended_at") or metadata.get("actual_completed_at")
                or metadata.get("frame_capture_completed_at"))
        if not stop and metadata.get("status") in TERMINAL and not metadata.get("preview_video_encoding_completed_at"):
            stop = metadata.get("ended_at")
        duration = number(metadata.get("actual_duration_seconds"))
        effective = None
        if len(originals) > 1:
            timestamps = [item[1] for item in originals]
            effective = (max(timestamps) - min(timestamps)) / (len(timestamps) - 1)
        settings = metadata.get("capture_settings")
        settings = settings if isinstance(settings, dict) else {}
        mode, exposure, exposure_range = exposure_info(folder, metadata, settings)
        source = middle or (preview if video.get("duration") else None)
        item = {
            "mission_id": folder.name,
            "media_type": "mission",
            "title": metadata.get("name") or "Time-lapse",
            "captured_at": start or metadata.get("created_at") or folder.name[:10],
            "start": start,
            "stop": stop,
            "status": metadata.get("status"),
            "preview_state": metadata.get("preview_video_state"),
            "partial_preview": bool(metadata.get("partial_preview")),
            "completed_early": bool(metadata.get("completed_early")),
            "capture_duration": duration if duration is not None else elapsed(start, stop),
            "frame_count": len(originals),
            "total_bytes": total,
            "image_bytes": image_bytes,
            "video_bytes": video_bytes,
            "thumbnail": bool(source),
            "original_resolution": resolution,
            "filename": preview.name if preview else None,
            "uhd": uhd_video,
            "uhd_state": ("completed" if uhd else
                          "missing" if metadata.get("uhd_state") == "completed" else metadata.get("uhd_state")),
            "uhd_error": metadata.get("uhd_error") if not uhd else None,
            "preview_bytes": preview.stat().st_size if preview else None,
            "video": video,
            "exposure_mode": mode,
            "exposure_seconds": exposure,
            "adaptive_range": exposure_range,
            "requested_interval": number(metadata.get("capture_interval_seconds")) or number(settings.get("interval_seconds")),
            "effective_interval": effective if effective else None,
            "skipped_slots": number(metadata.get("skipped_capture_slots")),
            "deletion_hold": deletion_hold(folder.name, metadata),
        }
        self._entries[folder.name] = (stamp, now, item, source, preview, uhd)
        return item, source, preview, uhd

    def catalog(self):
        stills = self._storage.list_captures()
        missions = []
        with self._lock:
            seen = set()
            for folder in self._storage.root.iterdir():
                try:
                    entry = self._entry(folder)
                    if entry:
                        missions.append(entry[0])
                        seen.add(folder.name)
                except (OSError, ValueError) as error:
                    self._storage._logger.warning("Unable to index mission %s: %s", folder.name, error)
            for mission_id in self._entries.keys() - seen:
                self._entries.pop(mission_id)
                self._posters.pop(mission_id, None)
        return {
            "items": sorted(stills + missions, key=lambda item: item["captured_at"], reverse=True),
            "summary": {
                "still_count": len(stills),
                "mission_count": len(missions),
                "frame_count": sum(item["frame_count"] for item in missions),
                "image_bytes": sum(item["image_bytes"] for item in missions),
                "video_bytes": sum(item["video_bytes"] for item in missions),
                "mission_bytes": sum(item["total_bytes"] for item in missions),
                "free_bytes": self._storage.status()["free_bytes"],
            },
        }

    def thumbnail(self, mission_id: str) -> bytes:
        if not MISSION_ID.fullmatch(mission_id):
            raise CameraQError("mission_not_found", "Mission was not found.", 404)
        try:
            with self._lock:
                entry = self._entry(self._storage.root / mission_id)
                if entry and entry[1]:
                    item, source, _, _ = entry
                    stat = source.stat()
                    key = (source, stat.st_mtime_ns, stat.st_size)
                    saved = self._posters.get(mission_id)
                    if saved and saved[0] == key:
                        return saved[1]
                    if source.suffix.lower() == ".mp4":
                        frame = subprocess.run(
                            ["ffmpeg", "-v", "error", "-nostdin", "-ss",
                             str(item["video"]["duration"] / 2), "-i", str(source),
                             "-frames:v", "1", "-vf", "scale=480:-2",
                             "-f", "image2pipe", "-vcodec", "mjpeg", "pipe:1"],
                            capture_output=True, check=True, timeout=7,
                        ).stdout
                        if not frame:
                            raise ValueError("No frame extracted")
                    else:
                        with Image.open(source) as image:
                            image.draft("RGB", (480, 360))
                            image.thumbnail((480, 360))
                            output = io.BytesIO()
                            image.convert("RGB").save(output, format="JPEG", quality=75)
                            frame = output.getvalue()
                    if len(self._posters) >= 128:
                        self._posters.pop(next(iter(self._posters)))
                    self._posters[mission_id] = key, frame
                    return frame
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            self._storage._logger.warning("Unable to create thumbnail for %s: %s", mission_id, error)
        raise CameraQError("thumbnail_unavailable", "Mission thumbnail is unavailable.", 404)

    def viewing_copy(self, mission_id: str) -> Path | None:
        if MISSION_ID.fullmatch(mission_id):
            with self._lock:
                entry = self._entry(self._storage.root / mission_id)
                if entry and entry[3]:
                    path = entry[3]
                    if not path.parent.is_symlink() and regular(path):
                        return path
        return None

    def preview(self, mission_id: str) -> Path:
        if MISSION_ID.fullmatch(mission_id):
            with self._lock:
                folder = self._storage.root / mission_id
                entry = self._entry(folder)
                if entry and entry[2]:
                    path = entry[2]
                    if not path.parent.is_symlink() and regular(path):
                        return path
        raise CameraQError("media_not_found", "Mission preview is unavailable.", 404)


def deletion_hold_for_processing(metadata):
    return metadata.get("status") not in TERMINAL or metadata.get("preview_video_state") in PROCESSING
