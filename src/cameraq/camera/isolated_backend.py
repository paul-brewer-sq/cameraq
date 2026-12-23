from __future__ import annotations

import contextlib
import importlib
import io
import multiprocessing
import queue
import threading
import time
import traceback
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any

from cameraq.config import AppConfig

from .base import FrameOutput
from .exposure import ExposureControlError, ImageStorageError


class CameraWorkerError(RuntimeError):
    """A camera worker command returned an error or lost its process."""

    def __init__(
        self,
        message: str,
        *,
        error_type: str = "CameraWorkerError",
        remote_traceback: str | None = None,
    ) -> None:
        super().__init__(message)
        self.error_type = error_type
        self.remote_traceback = remote_traceback


class CameraWorkerTimeout(CameraWorkerError, TimeoutError):
    """A native-backed camera command exceeded its hard process deadline."""


class CameraWorkerExited(CameraWorkerError):
    """The isolated camera owner exited or lost its IPC connection."""


class _WorkerPreviewOutput(io.BufferedIOBase):
    """Keep only the newest JPEGs when the parent preview bridge is behind."""

    def __init__(self, frame_queue: Any) -> None:
        super().__init__()
        self._frame_queue = frame_queue

    def writable(self) -> bool:
        return True

    def write(self, frame: bytes) -> int:
        payload = bytes(frame)
        try:
            self._frame_queue.put_nowait(payload)
        except queue.Full:
            with contextlib.suppress(queue.Empty):
                self._frame_queue.get_nowait()
            with contextlib.suppress(queue.Full):
                self._frame_queue.put_nowait(payload)
        return len(payload)


def _load_backend(factory_path: str, factory_kwargs: dict[str, Any]) -> Any:
    module_name, separator, attribute = factory_path.partition(":")
    if not separator or not module_name or not attribute:
        raise RuntimeError(f"Invalid camera worker factory path: {factory_path!r}")
    factory = getattr(importlib.import_module(module_name), attribute)
    return factory(**factory_kwargs)


def _camera_worker_main(
    connection: Connection,
    preview_queue: Any,
    progress: Any,
    factory_path: str,
    factory_kwargs: dict[str, Any],
) -> None:
    """Own Picamera2 for this process lifetime and execute serialized commands."""

    backend = _load_backend(factory_path, factory_kwargs)
    if hasattr(backend, "capture_progress"):
        backend.capture_progress = progress
    preview_output = _WorkerPreviewOutput(preview_queue)
    try:
        while True:
            try:
                request = connection.recv()
            except EOFError:
                return
            request_id = request.get("id")
            command = request.get("command")
            arguments = request.get("arguments", ())
            keyword_arguments = request.get("keyword_arguments", {})
            try:
                if command == "start_preview":
                    result = backend.start_preview(preview_output)
                else:
                    method = getattr(backend, command)
                    result = method(*arguments, **keyword_arguments)
                connection.send({"id": request_id, "ok": True, "result": result})
                if command == "shutdown":
                    return
            except Exception as exc:
                with contextlib.suppress(Exception):
                    connection.send(
                        {
                            "id": request_id,
                            "ok": False,
                            "error_type": type(exc).__name__,
                            "message": str(exc),
                            "traceback": traceback.format_exc(),
                        }
                    )
    finally:
        with contextlib.suppress(Exception):
            backend.shutdown()
        with contextlib.suppress(Exception):
            connection.close()


class IsolatedCameraBackend:
    """Parent-side proxy for a killable, restartable camera owner process."""

    def __init__(
        self,
        *,
        factory_path: str = "cameraq.camera.picamera2_backend:Picamera2Backend",
        factory_kwargs: dict[str, Any] | None = None,
        multiprocessing_context: Any | None = None,
    ) -> None:
        self._factory_path = factory_path
        self._factory_kwargs = dict(factory_kwargs or {})
        self._context = multiprocessing_context or multiprocessing.get_context("spawn")
        self._command_lock = threading.Lock()
        self._process_lock = threading.RLock()
        self._process: Any | None = None
        self._connection: Connection | None = None
        self._preview_queue: Any | None = None
        self._preview_output: FrameOutput | None = None
        self._preview_bridge_stop: threading.Event | None = None
        self._preview_bridge: threading.Thread | None = None
        self._config: AppConfig | None = None
        self._info: dict[str, Any] = {}
        self._generation = 0
        self._request_sequence = 0
        self._active_request: str | None = None
        self._progress = None
        self._restart_timeout_seconds = 20.0
        self._termination_grace_seconds = 1.0

    def configure_reliability(
        self,
        *,
        restart_timeout_seconds: float,
        termination_grace_seconds: float,
    ) -> None:
        self._restart_timeout_seconds = restart_timeout_seconds
        self._termination_grace_seconds = termination_grace_seconds

    def initialize(self, config: AppConfig) -> None:
        self._config = config
        self.configure_reliability(
            restart_timeout_seconds=config.reliability.camera_restart_timeout_seconds,
            termination_grace_seconds=config.reliability.worker_termination_grace_seconds,
        )
        self._start_worker()
        try:
            self._request(
                "initialize",
                config,
                timeout_seconds=self._restart_timeout_seconds,
            )
            self._info = self._request(
                "info",
                timeout_seconds=self._restart_timeout_seconds,
            )
        except Exception:
            self._terminate_worker()
            raise

    def configure(self, config: AppConfig) -> None:
        self._request("configure", config, timeout_seconds=self._restart_timeout_seconds)
        self._config = config
        self.configure_reliability(
            restart_timeout_seconds=config.reliability.camera_restart_timeout_seconds,
            termination_grace_seconds=config.reliability.worker_termination_grace_seconds,
        )
        self._info = self._request(
            "info", timeout_seconds=self._restart_timeout_seconds
        )

    def info(self) -> dict[str, Any]:
        with self._process_lock:
            process = self._process
            result = dict(self._info)
            result.update(
                {
                    "worker_isolation": "process",
                    "worker_alive": bool(process and process.is_alive()),
                    "worker_pid": process.pid if process else None,
                    "worker_generation": self._generation,
                    "worker_active_command": self._active_request,
                }
            )
            return result

    def start_preview(self, output: FrameOutput) -> None:
        self._request(
            "start_preview", timeout_seconds=self._restart_timeout_seconds
        )
        self._start_preview_bridge(output)

    def stop_preview(self) -> None:
        try:
            self._request(
                "stop_preview", timeout_seconds=self._restart_timeout_seconds
            )
        finally:
            self._stop_preview_bridge()

    def capture_file(self, path: Path) -> None:
        self.capture_file_bounded(path, self._restart_timeout_seconds)

    def capture_file_bounded(self, path: Path, timeout_seconds: float) -> None:
        self._request(
            "capture_file",
            path,
            timeout_seconds=timeout_seconds,
        )

    def capture_timelapse_file(
        self, path: Path, timeout_seconds: float, *, ceiling: float | None,
    ) -> dict[str, Any] | None:
        if self._info.get("backend") != "picamera2":
            self.capture_file_bounded(path, timeout_seconds)
            return None
        return self._request("capture_timelapse_file", path, ceiling=ceiling, timeout_seconds=timeout_seconds)

    def set_exposure(self, exposure_time_seconds: float) -> None:
        self._request(
            "set_exposure",
            exposure_time_seconds,
            timeout_seconds=self._restart_timeout_seconds,
        )

    def restart(self, config: AppConfig, *, timeout_seconds: float) -> None:
        """Replace the complete native process and initialize a clean pipeline."""

        self._stop_preview_bridge()
        with self._process_lock:
            worker_alive = bool(self._process and self._process.is_alive())
        if worker_alive:
            try:
                self._request(
                    "shutdown",
                    timeout_seconds=min(5.0, timeout_seconds),
                )
            except Exception:
                self._terminate_worker()
            else:
                self._terminate_worker(terminate_first=False)
        else:
            self._terminate_worker()
        self._config = config
        self._start_worker()
        try:
            self._request("initialize", config, timeout_seconds=timeout_seconds)
            self._info = self._request("info", timeout_seconds=timeout_seconds)
        except Exception:
            self._terminate_worker()
            raise

    def abort_active_operation(self) -> bool:
        """Terminate a worker without waiting for its blocked command lock."""

        with self._process_lock:
            if self._active_request is None or self._process is None:
                return False
        self._terminate_worker()
        return True

    def shutdown(self) -> None:
        self._stop_preview_bridge()
        with self._process_lock:
            available = self._process is not None
        if not available:
            return
        try:
            self._request(
                "shutdown",
                timeout_seconds=min(5.0, self._restart_timeout_seconds),
            )
        except Exception:
            self._terminate_worker()
        else:
            self._terminate_worker(terminate_first=False)
        self._info = {}
        self._config = None

    def _start_worker(self) -> None:
        with self._process_lock:
            if self._process is not None:
                raise RuntimeError("Camera worker is already running.")
            parent_connection, child_connection = self._context.Pipe(duplex=True)
            preview_queue = self._context.Queue(maxsize=2)
            # A small lock-free breadcrumb survives a native stall or worker
            # termination. Never block recovery on a lock owned by that worker.
            self._progress = self._context.RawArray("c", 160)
            process = self._context.Process(
                target=_camera_worker_main,
                args=(
                    child_connection,
                    preview_queue,
                    self._progress,
                    self._factory_path,
                    self._factory_kwargs,
                ),
                name="cameraq-camera-worker",
                daemon=True,
            )
            process.start()
            child_connection.close()
            self._generation += 1
            self._process = process
            self._connection = parent_connection
            self._preview_queue = preview_queue

    def _request(
        self,
        command: str,
        *arguments: Any,
        timeout_seconds: float,
        **keyword_arguments: Any,
    ) -> Any:
        with self._command_lock:
            unavailable_error: CameraWorkerError | None = None
            unavailable_generation: int | None = None
            with self._process_lock:
                process = self._process
                connection = self._connection
                generation = self._generation
                if process is not None and not process.is_alive():
                    exit_code = process.exitcode
                    unavailable_generation = generation
                    unavailable_error = CameraWorkerExited(
                        f"Camera worker exited before {command}"
                        + (
                            f" with exit code {exit_code}."
                            if exit_code is not None
                            else "."
                        ),
                        error_type="CameraWorkerExited",
                    )
                elif process is None or connection is None:
                    unavailable_error = CameraWorkerError(
                        f"Camera worker is unavailable before {command}."
                    )
            if unavailable_error is not None:
                if unavailable_generation is not None:
                    self._terminate_worker(
                        expected_generation=unavailable_generation,
                        terminate_first=False,
                    )
                raise unavailable_error
            assert process is not None
            assert connection is not None
            with self._process_lock:
                self._request_sequence += 1
                request_id = self._request_sequence
                self._active_request = command
                progress = self._progress
                progress.value = b"dispatched"
                worker_pid = process.pid

            def diagnostic() -> str:
                phase = progress.value.decode("ascii", errors="replace")
                return f"worker={worker_pid} generation={generation} stage={phase}"

            request = {
                "id": request_id,
                "command": command,
                "arguments": arguments,
                "keyword_arguments": keyword_arguments,
            }
            try:
                connection.send(request)
                if not connection.poll(max(0.001, timeout_seconds)):
                    self._terminate_worker(expected_generation=generation)
                    raise CameraWorkerTimeout(
                        f"Camera {command} exceeded its {timeout_seconds:.3f} second deadline. {diagnostic()}",
                        error_type="CameraWorkerTimeout",
                    )
                response = connection.recv()
            except CameraWorkerTimeout:
                raise
            except (BrokenPipeError, EOFError, OSError) as exc:
                self._terminate_worker(expected_generation=generation)
                detail = str(exc).strip() or "connection closed without a response"
                raise CameraWorkerExited(
                    f"Camera worker exited during {command}: {detail}. {diagnostic()}",
                    error_type=type(exc).__name__,
                ) from exc
            finally:
                with self._process_lock:
                    if generation == self._generation:
                        self._active_request = None
            if response.get("id") != request_id:
                raise CameraWorkerError(
                    f"Camera worker returned an invalid response during {command}."
                )
            if not response.get("ok"):
                for kind in (ExposureControlError, ImageStorageError):
                    if response.get("error_type") == kind.__name__:
                        raise kind(response["message"])
                raise CameraWorkerError(
                    response.get("message") or f"Camera {command} failed.",
                    error_type=response.get("error_type", "CameraWorkerError"),
                    remote_traceback=response.get("traceback"),
                )
            return response.get("result")

    def _start_preview_bridge(self, output: FrameOutput) -> None:
        self._stop_preview_bridge()
        stop_event = threading.Event()
        with self._process_lock:
            frame_queue = self._preview_queue
        if frame_queue is None:
            raise CameraWorkerError("Camera preview queue is unavailable.")
        self._preview_output = output
        self._preview_bridge_stop = stop_event
        self._preview_bridge = threading.Thread(
            target=self._bridge_preview,
            args=(frame_queue, output, stop_event),
            name="cameraq-camera-preview-bridge",
            daemon=True,
        )
        self._preview_bridge.start()

    @staticmethod
    def _bridge_preview(
        frame_queue: Any,
        output: FrameOutput,
        stop_event: threading.Event,
    ) -> None:
        while not stop_event.is_set():
            try:
                frame = frame_queue.get(timeout=0.25)
            except queue.Empty:
                continue
            except (EOFError, OSError, ValueError):
                return
            try:
                output.write(frame)
            except Exception:
                return

    def _stop_preview_bridge(self) -> None:
        stop_event = self._preview_bridge_stop
        thread = self._preview_bridge
        if stop_event is not None:
            stop_event.set()
        if thread and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1)
        self._preview_output = None
        self._preview_bridge_stop = None
        self._preview_bridge = None

    def _terminate_worker(
        self,
        *,
        expected_generation: int | None = None,
        terminate_first: bool = True,
    ) -> None:
        self._stop_preview_bridge()
        with self._process_lock:
            if (
                expected_generation is not None
                and expected_generation != self._generation
            ):
                return
            process = self._process
            connection = self._connection
            preview_queue = self._preview_queue
            self._process = None
            self._connection = None
            self._preview_queue = None
            self._active_request = None
        if process is not None:
            if terminate_first and process.is_alive():
                with contextlib.suppress(Exception):
                    process.terminate()
            with contextlib.suppress(Exception):
                process.join(timeout=self._termination_grace_seconds)
            if process.is_alive():
                with contextlib.suppress(Exception):
                    process.kill()
                with contextlib.suppress(Exception):
                    process.join(timeout=self._termination_grace_seconds)
            with contextlib.suppress(Exception):
                process.close()
        if connection is not None:
            with contextlib.suppress(Exception):
                connection.close()
        if preview_queue is not None:
            with contextlib.suppress(Exception):
                preview_queue.cancel_join_thread()
            with contextlib.suppress(Exception):
                preview_queue.close()
