from __future__ import annotations

import queue
import re
import shutil
import signal
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from cameraq.capture import uhd
from cameraq.errors import CameraQError
from cameraq.storage import StorageService
from cameraq.storage.library import media_info, valid_uhd

PreviewUpdateCallback = Callable[[str, dict[str, Any]], None]


class PreviewVideoService:
    """Serialize preview and UHD encodes in one background worker."""

    FRAMERATE = 30
    FILTER = (
        "scale=1920:1080:force_original_aspect_ratio=decrease,"
        "pad=1920:1080:(ow-iw)/2:(oh-ih)/2"
    )

    def __init__(
        self,
        storage: StorageService,
        logger: Any,
        *,
        update_callback: PreviewUpdateCallback,
        ffmpeg_locator: Callable[[str], str | None] | None = None,
        process_factory: Callable[..., Any] | None = None,
        initially_held: bool = False,
    ) -> None:
        self._storage = storage
        self._logger = logger
        self._update_callback = update_callback
        self._ffmpeg_locator = ffmpeg_locator or shutil.which
        self._process_factory = process_factory or subprocess.Popen
        self._queue: queue.Queue[tuple[str, str] | None] = queue.Queue()
        self._condition = threading.Condition(threading.RLock())
        self._shutdown_event = threading.Event()
        self._capture_holds = int(initially_held)
        self._uhd_frames: dict[str, int] = {}
        self._process: Any | None = None
        self._process_suspended = False
        self._queued_missions: set[str] = set()
        interrupted_missions = self._interrupted_jobs()
        self._worker = threading.Thread(
            target=self._work,
            name="cameraq-preview-video",
            daemon=True,
        )
        self._worker.start()
        for metadata in interrupted_missions:
            mission_id = metadata.get("mission_id")
            if isinstance(mission_id, str):
                if metadata.get("status") == "completed" and metadata.get("uhd_state") in {"pending", "queued", "processing"}:
                    self._queue_uhd(mission_id)
                    continue
                self.enqueue(
                    mission_id,
                    partial=bool(metadata.get("partial_preview")),
                )

    @classmethod
    def ffmpeg_arguments(cls, executable: str) -> list[str]:
        return [
            executable,
            "-y",
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-framerate",
            str(cls.FRAMERATE),
            "-i",
            "frame_%06d.jpg",
            "-vf",
            cls.FILTER,
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            StorageService.PREVIEW_VIDEO_FILENAME,
        ]

    def enqueue(self, mission_id: str, *, partial: bool | None = None) -> None:
        current = self._storage.mission(mission_id)
        partial_preview = (
            bool(current.get("partial_preview"))
            if partial is None
            else bool(partial)
        )
        output_path = self._storage.preview_video_path(mission_id)
        if self._is_valid_mp4(output_path):
            completed_at = self._now_iso()
            terminal_values = (
                {
                    "status": "failed",
                    "ended_at": current.get("ended_at") or completed_at,
                }
                if partial_preview
                else {"status": "completed", "ended_at": completed_at}
            )
            metadata = self._storage.update_mission(
                mission_id,
                **terminal_values,
                partial_preview=partial_preview,
                preview_video_state="completed",
                preview_video_filename=output_path.name,
                preview_video_path=f"images/{output_path.name}",
                preview_video_encoding_completed_at=completed_at,
                preview_video_error=None,
            )
            self._logger.info(
                "Preview encoding skipped; valid output already exists: %s (mission=%s).",
                output_path.name,
                mission_id,
            )
            self._notify_preview(mission_id, metadata)
            return

        with self._condition:
            if mission_id in self._queued_missions:
                return
            self._queued_missions.add(mission_id)
        status_values = (
            {
                "status": "failed",
                "ended_at": current.get("ended_at"),
            }
            if partial_preview
            else {"status": "generating_preview"}
        )
        metadata = self._storage.update_mission(
            mission_id,
            **status_values,
            partial_preview=partial_preview,
            preview_video_state="queued",
            preview_video_filename=output_path.name,
            preview_video_path=f"images/{output_path.name}",
            preview_video_encoding_started_at=None,
            preview_video_encoding_completed_at=None,
            preview_video_error=None,
        )
        self._notify_preview(mission_id, metadata)
        self._queue.put(("preview", mission_id))

    def suspend_for_capture(self) -> None:
        """Pause encoding so camera capture always has resource priority."""
        with self._condition:
            self._capture_holds += 1
            process = self._process
            if (
                process is None
                or self._process_suspended
                or process.poll() is not None
            ):
                return
            try:
                process.send_signal(signal.SIGSTOP)
                self._process_suspended = True
                self._logger.info("Preview encoding paused while camera capture is active.")
            except Exception as exc:
                self._logger.warning(
                    "Preview encoding could not be paused; it will be stopped to protect capture: %s",
                    exc,
                )
                try:
                    process.terminate()
                except Exception:
                    self._logger.exception(
                        "Preview encoding could not be stopped after pause failure."
                    )

    def resume_after_capture(self) -> None:
        with self._condition:
            self._capture_holds = max(0, self._capture_holds - 1)
            if self._capture_holds:
                return
            process = self._process
            if (
                process is not None
                and self._process_suspended
                and process.poll() is None
            ):
                try:
                    process.send_signal(signal.SIGCONT)
                    self._logger.info("Preview encoding resumed after camera capture.")
                except Exception as exc:
                    self._logger.warning(
                        "Preview encoding could not be resumed: %s", exc
                    )
                    try:
                        process.terminate()
                    except Exception:
                        self._logger.exception(
                            "Preview encoding could not be stopped after resume failure."
                        )
            self._process_suspended = False
            self._condition.notify_all()

    def shutdown(self) -> None:
        self._shutdown_event.set()
        with self._condition:
            process = self._process
            if process is not None and process.poll() is None:
                try:
                    if self._process_suspended:
                        process.send_signal(signal.SIGCONT)
                        self._process_suspended = False
                    process.terminate()
                except Exception:
                    self._logger.exception("Preview encoding did not stop cleanly.")
            self._condition.notify_all()
        self._queue.put(None)
        if self._worker.is_alive() and self._worker is not threading.current_thread():
            self._worker.join(timeout=5)

    def _notify_preview(self, mission_id: str, metadata: dict) -> None:
        self._update_callback(mission_id, metadata)
        if metadata.get("status") == "completed" and metadata.get("uhd_state") == "pending":
            self._queue_uhd(mission_id)

    def _queue_uhd(self, mission_id: str) -> None:
        with self._condition:
            if mission_id in self._uhd_frames:
                return
            self._storage.update_mission(mission_id, uhd_state="queued", uhd_error=None)
            self._uhd_frames[mission_id] = 0
            self._queue.put(("uhd", mission_id))

    def request_uhd(self, mission_id: str) -> None:
        # The capture service serializes operator requests with mission deletion.
        with self._condition:
            if mission_id in self._uhd_frames:
                return
        self._storage.uhd_sources(mission_id)
        if self._storage.library.viewing_copy(mission_id) is None:
            self._queue_uhd(mission_id)

    def add_progress(self, catalog: dict) -> dict:
        with self._condition:
            for i, item in enumerate(catalog["items"]):
                frames = self._uhd_frames.get(item["mission_id"])
                if frames is not None:
                    # Never mutate the cached catalog, even when capture suspends a job.
                    catalog["items"][i] = dict(item, uhd_frames=frames, uhd_paused=bool(self._capture_holds))
        return catalog

    def _work(self) -> None:
        while True:
            job = self._queue.get()
            if job is None or self._shutdown_event.is_set():
                self._queue.task_done()
                return
            kind, mission_id = job
            try:
                if kind == "uhd":
                    self._encode_uhd(mission_id)
                else:
                    self._encode(mission_id)
            except Exception as exc:
                self._logger.exception("%s encoding failed for %s", kind, mission_id)
                if kind == "preview":
                    self._fail_job(mission_id, f"Preview encoding failed: {exc}")
                elif not self._shutdown_event.is_set():
                    try:
                        self._storage.update_mission(mission_id, uhd_state="failed", uhd_error=str(exc))
                    except Exception:
                        self._logger.exception("Could not save 4K failure for %s", mission_id)
            finally:
                with self._condition:
                    if kind == "uhd":
                        self._uhd_frames.pop(mission_id, None)
                    else:
                        self._queued_missions.discard(mission_id)
                self._queue.task_done()

    def _encode_uhd(self, mission_id: str) -> None:
        with self._condition:
            self._condition.wait_for(lambda: not self._capture_holds or self._shutdown_event.is_set())
            if self._shutdown_event.is_set():
                return
        images, count = self._storage.uhd_sources(mission_id)
        partial, final = uhd.output_paths(images)
        existing = self._storage.library.viewing_copy(mission_id)
        if existing:
            self._storage.update_mission(mission_id, uhd_state="completed", uhd_filename=existing.name)
            return
        executable = self._ffmpeg_locator("ffmpeg")
        if not executable or not self._ffmpeg_locator("ffprobe"):
            raise CameraQError("encoder_missing", "4K requires FFmpeg and ffprobe.")
        partial.unlink(missing_ok=True)
        uhd.check_space(self._storage.status(), count)
        self._storage.update_mission(
            mission_id, uhd_state="processing", uhd_started_at=self._now_iso(),
            uhd_completed_at=None, uhd_error=None,
        )
        started = time.monotonic()
        try:
            code, _, stderr = self._run_encoder(uhd.arguments(executable, count, partial), images, mission_id)
            if self._shutdown_event.is_set():
                return  # Persist processing so startup requeues the job.
            if code:
                raise RuntimeError(f"4K encoder exited with status {code}. {self._diagnostic(stderr)}")
            info = media_info(partial, count=True)
            if not valid_uhd(info, count):
                raise RuntimeError("4K verification failed. Check the frame count and video format.")
            partial.replace(final)
            elapsed = round(time.monotonic() - started, 3)
            self._storage.update_mission(
                mission_id, uhd_state="completed", uhd_filename=final.name, uhd_video=info,
                uhd_bytes=final.stat().st_size, uhd_completed_at=self._now_iso(), uhd_elapsed_seconds=elapsed,
            )
            self._logger.info("4K complete: %s, %s frames in %.3fs", mission_id, count, elapsed)
        finally:
            partial.unlink(missing_ok=True)

    def _run_encoder(self, arguments: list[str], folder: Path, progress_id: str | None = None):
        with self._condition:
            self._condition.wait_for(lambda: not self._capture_holds or self._shutdown_event.is_set())
            if self._shutdown_event.is_set():
                return -1, "", ""
            process = self._process_factory(
                arguments, cwd=folder, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            self._process = process
        try:
            while True:
                try:
                    stdout, stderr = process.communicate(timeout=2) if progress_id else process.communicate()
                    return process.returncode, stdout, stderr
                except subprocess.TimeoutExpired as exc:
                    # communicate retains partial stdout between timeouts.
                    completed = re.findall(rb"(?m)^frame=(\d+)", exc.output or b"")
                    if completed:
                        with self._condition:
                            self._uhd_frames[progress_id] = int(completed[-1])
        finally:
            with self._condition:
                self._process = None
                self._process_suspended = False
                self._condition.notify_all()

    def _encode(self, mission_id: str) -> None:
        output_path = self._storage.preview_video_path(mission_id)
        if self._shutdown_event.is_set():
            self._fail_job(
                mission_id,
                "Preview encoding was interrupted by application shutdown.",
            )
            return
        if self._is_valid_mp4(output_path):
            self._complete_existing_output(mission_id, output_path)
            return

        executable = self._ffmpeg_locator("ffmpeg")
        if not executable:
            self._fail_job(
                mission_id,
                "Preview encoding could not start because ffmpeg is not installed or not on PATH.",
            )
            return

        arguments = self.ffmpeg_arguments(executable)
        started_at = self._now_iso()
        started_monotonic = time.monotonic()
        metadata = self._storage.update_mission(
            mission_id,
            preview_video_state="processing",
            preview_video_encoding_started_at=started_at,
            preview_video_error=None,
        )
        self._notify_preview(mission_id, metadata)
        self._logger.info(
            "Preview encoding started: mission=%s output=%s.",
            mission_id,
            output_path.name,
        )

        code, stdout, stderr = self._run_encoder(arguments, output_path.parent)
        elapsed = round(max(0.0, time.monotonic() - started_monotonic), 3)
        if code == 0 and self._is_valid_mp4(output_path):
            completed_at = self._now_iso()
            current = self._storage.mission(mission_id)
            partial_preview = bool(current.get("partial_preview"))
            terminal_values = (
                {
                    "status": "failed",
                    "ended_at": current.get("ended_at") or completed_at,
                }
                if partial_preview
                else {"status": "completed", "ended_at": completed_at}
            )
            metadata = self._storage.update_mission(
                mission_id,
                **terminal_values,
                preview_video_state="completed",
                preview_video_encoding_completed_at=completed_at,
                preview_video_error=None,
            )
            self._logger.info(
                "Preview encoding completed: mission=%s elapsed=%.3fs output=%s.",
                mission_id,
                elapsed,
                output_path.name,
            )
            self._notify_preview(mission_id, metadata)
            return

        diagnostic = self._diagnostic(stderr or stdout)
        if self._shutdown_event.is_set():
            message = "Preview encoding was interrupted by application shutdown."
        elif code == 0:
            message = "ffmpeg reported success but did not create a valid preview MP4."
        else:
            message = f"ffmpeg exited with status {code}."
        if diagnostic:
            message = f"{message} {diagnostic}"
        self._fail_job(mission_id, message, elapsed=elapsed)

    def _complete_existing_output(self, mission_id: str, output_path: Path) -> None:
        completed_at = self._now_iso()
        current = self._storage.mission(mission_id)
        partial_preview = bool(current.get("partial_preview"))
        terminal_values = (
            {
                "status": "failed",
                "ended_at": current.get("ended_at") or completed_at,
            }
            if partial_preview
            else {"status": "completed", "ended_at": completed_at}
        )
        metadata = self._storage.update_mission(
            mission_id,
            **terminal_values,
            preview_video_state="completed",
            preview_video_filename=output_path.name,
            preview_video_path=f"images/{output_path.name}",
            preview_video_encoding_completed_at=completed_at,
            preview_video_error=None,
        )
        self._logger.info(
            "Preview encoding skipped; valid output already exists: %s (mission=%s).",
            output_path.name,
            mission_id,
        )
        self._notify_preview(mission_id, metadata)

    def _fail_job(
        self,
        mission_id: str,
        message: str,
        *,
        elapsed: float | None = None,
    ) -> None:
        completed_at = self._now_iso()
        try:
            current = self._storage.mission(mission_id)
            partial_preview = bool(current.get("partial_preview"))
            terminal_values = (
                {
                    "status": "failed",
                    "ended_at": current.get("ended_at") or completed_at,
                }
                if partial_preview
                else {"status": "completed", "ended_at": completed_at}
            )
            metadata = self._storage.update_mission(
                mission_id,
                **terminal_values,
                frame_capture_completed=not partial_preview,
                preview_video_state="failed",
                preview_video_encoding_completed_at=completed_at,
                preview_video_error=message,
            )
            self._storage.record_mission_error(mission_id, message)
            metadata = self._storage.mission(mission_id)
        except Exception:
            self._logger.exception(
                "Preview failure metadata could not be recorded for mission %s.",
                mission_id,
            )
            return
        elapsed_text = "unknown" if elapsed is None else f"{elapsed:.3f}s"
        self._logger.error(
            "Preview encoding failed: mission=%s elapsed=%s output=%s error=%s",
            mission_id,
            elapsed_text,
            StorageService.PREVIEW_VIDEO_FILENAME,
            message,
        )
        self._notify_preview(mission_id, metadata)

    def _interrupted_jobs(self) -> list[dict[str, Any]]:
        interrupted: list[dict[str, Any]] = []
        for metadata in self._storage.interrupted_preview_missions():
            mission_id = metadata.get("mission_id")
            if not isinstance(mission_id, str):
                continue
            interrupted.append(metadata)
            self._logger.warning(
                "Video generation will resume after application restart: mission=%s partial=%s.",
                mission_id,
                bool(metadata.get("partial_preview")),
            )
        return interrupted

    @staticmethod
    def _diagnostic(value: str | None) -> str:
        if not value:
            return ""
        compact = " ".join(value.strip().split())
        return compact[-1000:]

    @staticmethod
    def _is_valid_mp4(path: Path) -> bool:
        try:
            size = path.stat().st_size
            if size < 16:
                return False
            with path.open("rb") as handle:
                prefix = handle.read(min(size, 1024 * 1024))
                if size > len(prefix):
                    handle.seek(max(0, size - 1024 * 1024))
                    suffix = handle.read()
                else:
                    suffix = b""
            sample = prefix + suffix
            return b"ftyp" in sample and b"moov" in sample
        except OSError:
            return False

    @staticmethod
    def _now_iso() -> str:
        return datetime.now().astimezone().isoformat(timespec="seconds")
