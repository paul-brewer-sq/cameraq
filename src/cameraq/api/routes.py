from __future__ import annotations

import io
from datetime import datetime
from typing import Any, Iterable

from flask import Blueprint, Response, current_app, request, send_file, stream_with_context
from PIL import Image

from cameraq import __version__
from cameraq.config import TimelapseConfig
from cameraq.errors import CameraQError, StateConflictError
from cameraq.runtime import RuntimeServices

api = Blueprint("api", __name__, url_prefix="/api")
_EMPTY = object()
START_FIELDS = {"start_mode", "delay_hours", "delay_minutes", "time_of_day"}


def services() -> RuntimeServices:
    return current_app.extensions["cameraq_services"]


def success(data: Any = _EMPTY, status: int = 200) -> tuple[dict[str, Any], int]:
    return {"ok": True, "data": {} if data is _EMPTY else data}, status


def json_body(*, required: bool = True) -> dict[str, Any]:
    if not request.data and not required:
        return {}
    if not request.is_json:
        raise CameraQError("invalid_json", "Request body must use application/json.", 400)
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise CameraQError("invalid_json", "Request JSON must be an object.", 400)
    return data


def allow_fields(data: dict[str, Any], allowed: Iterable[str]) -> None:
    unknown = set(data) - set(allowed)
    if unknown:
        names = ", ".join(sorted(unknown))
        raise CameraQError("unknown_fields", f"Unknown request fields: {names}.", 400)


@api.get("/status")
def application_status():
    runtime = services()
    camera = runtime.camera.status()
    storage = runtime.storage.status()
    timelapse = runtime.capture.status()
    warnings: list[dict[str, str]] = []
    if camera["state"] == "recovering_camera":
        warnings.append(
            {
                "code": "camera_recovering",
                "message": timelapse.get("recovery_message")
                or "Camera recovery is in progress.",
            }
        )
    elif not camera["available"]:
        warnings.append({"code": "camera_unavailable", "message": camera["initialization_error"] or "Camera unavailable."})
    if storage["warning"]:
        warnings.append({"code": "storage_warning", "message": "Available storage is below the configured threshold."})
    if timelapse.get("preview_video_state") == "failed":
        warnings.append(
            {
                "code": "preview_generation_failed",
                "message": timelapse.get("preview_video_error")
                or "Frame capture succeeded, but preview generation failed.",
            }
        )
    return success(
        {
            "version": __version__,
            "camera_state": camera["state"],
            "camera": camera,
            "storage": storage,
            "preview_active": camera["preview_active"],
            "timelapse": timelapse,
            "active_mission": runtime.storage.active(),
            "warnings": warnings,
        }
    )


@api.get("/camera/status")
def camera_status():
    return success(services().camera.status())


@api.post("/camera/preview/start")
def preview_start():
    return success(services().camera.start_preview())


@api.post("/camera/preview/stop")
def preview_stop():
    return success(services().camera.stop_preview())


@api.get("/camera/preview/stream")
def preview_stream():
    camera = services().camera
    if not camera.preview_active:
        raise StateConflictError("preview_inactive", "Preview is not active.")

    def generate():
        sequence = 0
        boundary = b"--frame\r\n"
        prefix = boundary
        while camera.preview_active:
            next_sequence, frame = camera.preview_output.wait_for_frame(sequence, timeout=2)
            if next_sequence == sequence:
                continue
            sequence = next_sequence
            if frame is None:
                continue
            # Finish the part immediately, even if the next exposure is long.
            headers = f"Content-Type: image/jpeg\r\nContent-Length: {len(frame)}\r\n\r\n"
            yield prefix + headers.encode("ascii") + frame + b"\r\n" + boundary
            prefix = b""

    response = Response(
        stream_with_context(generate()), mimetype="multipart/x-mixed-replace; boundary=frame"
    )
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return response


@api.post("/camera/capture")
def capture_still():
    data = json_body(required=False)
    allow_fields(data, {"mission_name", "exposure_time_seconds"})
    return success(
        services().capture.capture_still(
            mission_name=data.get("mission_name"),
            exposure_time_seconds=data.get("exposure_time_seconds"),
        ),
        201,
    )


@api.get("/missions/active")
def active_mission():
    return success(services().storage.active())


@api.post("/missions")
def create_mission():
    data = json_body()
    allow_fields(data, {"name"})
    return success(services().capture.create_mission(data.get("name")), 201)


@api.get("/config")
def get_config():
    return success(services().config.get().to_dict())


@api.put("/config/image")
def update_image_config():
    data = json_body()
    allow_fields(data, {"width", "height", "format", "jpeg_quality"})
    runtime = services()
    candidate = runtime.config.propose_image(data)
    runtime.update_camera_config(candidate)
    runtime.logging.get_logger("config").info("Image configuration updated.")
    return success(candidate.to_dict())


@api.put("/config/orientation")
def update_orientation_config():
    data = json_body()
    allow_fields(data, {"rotation", "horizontal_mirror", "vertical_mirror"})
    runtime = services()
    candidate = runtime.config.propose_orientation(data)
    runtime.update_camera_config(candidate)
    runtime.logging.get_logger("config").info("Orientation configuration updated.")
    return success(candidate.to_dict())


@api.put("/config/timelapse")
def update_timelapse_config():
    data = json_body()
    allow_fields(
        data,
        {
            "exposure_mode",
            "lens_mm",
            "nighttime_target_seconds",
            "scheduled_start_at",
            *START_FIELDS,
            "allow_skipped_slots",
            "interval_seconds",
            "duration_hours",
            "duration_minutes",
            "duration_seconds",
            "frame_count",
            "exposure_time_seconds",
            "output_frame_rate",
        },
    )
    runtime = services()
    if "exposure_mode" in data and data["exposure_mode"] is None:
        raise CameraQError("invalid_exposure_mode", "Select an exposure mode.", 400)
    candidate = runtime.config.propose_timelapse(data)
    if candidate.timelapse.exposure_mode:
        runtime.capture.validate_plan(candidate.timelapse)
    runtime.update_non_camera_config(candidate)
    runtime.logging.get_logger("config").info("Time-lapse configuration updated.")
    return success(candidate.to_dict())


@api.post("/timelapse/plan")
def timelapse_plan():
    data = json_body()
    allow_fields(data, START_FIELDS | {"duration_seconds"})
    if not {"start_mode", "duration_seconds"} <= data.keys():
        raise CameraQError("invalid_plan", "Select a start mode and duration.")
    return success(services().capture.preview_window(TimelapseConfig.from_dict(data)))


@api.post("/timelapse/start")
def timelapse_start():
    data = json_body(required=False)
    if set(data) <= {"mission_name"}:
        plan = services().config.get().timelapse
        if plan.exposure_mode:
            data["committed"] = plan.to_dict()
    if "committed" in data:
        allow_fields(data, {"committed", "mission_name"})
        if not isinstance(data["committed"], dict):
            raise CameraQError("invalid_configuration", "Select a saved configuration.", 400)
        return success(services().capture.start_timelapse(
            mission_name=data.get("mission_name"), committed=data["committed"],
        ), 201)
    allow_fields(
        data,
        {
            "mission_name",
            "adaptive_exposure",
            "interval_seconds",
            "duration_hours",
            "duration_minutes",
            "duration_seconds",
            "frame_count",
            "exposure_time_seconds",
            "scheduled_start_at",
            *START_FIELDS,
        },
    )
    status = services().capture.start_timelapse(
        mission_name=data.get("mission_name"),
        adaptive_exposure=data.get("adaptive_exposure", False),
        interval_seconds=data.get("interval_seconds"),
        duration_hours=data.get("duration_hours"),
        duration_minutes=data.get("duration_minutes"),
        duration_seconds=data.get("duration_seconds"),
        frame_count=data.get("frame_count"),
        exposure_time_seconds=data.get("exposure_time_seconds"),
        scheduled_start_at=data.get("scheduled_start_at"),
        start_options={key: data[key] for key in START_FIELDS if key in data},
    )
    return success(status, 201)


@api.post("/timelapse/stop")
def timelapse_stop():
    return success(services().capture.stop_timelapse())


@api.get("/timelapse/status")
def timelapse_status():
    return success(services().capture.status())


@api.get("/timelapse/exposure")
def timelapse_exposure():
    return success(services().capture.live_exposure())


@api.put("/timelapse/exposure")
def update_timelapse_exposure():
    data = json_body()
    allow_fields(data, {"exposure_time_seconds"})
    if "exposure_time_seconds" not in data:
        raise CameraQError(
            "invalid_exposure",
            "Exposure must be auto or positive seconds.",
            400,
        )
    selected = data["exposure_time_seconds"]
    command_value = (
        "auto"
        if selected == 0
        else f"{selected:g}"
        if isinstance(selected, (int, float)) and not isinstance(selected, bool)
        else str(selected)
    )
    return success(
        services().capture.set_live_exposure(
            selected,
            source_command=f"cameraq exposure {command_value}",
        )
    )


@api.get("/storage/status")
def storage_status():
    return success(services().storage.status())


@api.get("/captures")
def capture_library():
    return success(services().storage.list_captures())


@api.get("/media")
def media_library():
    return success(services().storage.list_media())


@api.get("/library")
def mission_library():
    return success(services().capture.library_catalog())


@api.get("/library/missions/<mission_id>/thumbnail")
def mission_thumbnail(mission_id: str):
    frame = services().storage.library.thumbnail(mission_id)
    return send_file(io.BytesIO(frame), mimetype="image/jpeg", max_age=300)


@api.get("/library/missions/<mission_id>/preview")
@api.get("/library/missions/<mission_id>/preview/download", defaults={"download": True})
def mission_preview(mission_id: str, download: bool = False):
    path = services().storage.library.preview(mission_id)
    return send_file(path, mimetype="video/mp4", as_attachment=download,
                     download_name=path.name, conditional=True, max_age=0)


@api.get("/library/missions/<mission_id>/4k/download")
def download_uhd(mission_id: str):
    path = services().storage.library.viewing_copy(mission_id)
    if not path:
        raise CameraQError("media_not_found", "Verified 4K video is unavailable.", 404)
    return send_file(path, mimetype="video/mp4", as_attachment=True,
                     download_name=f"{mission_id}_4K.mp4", conditional=True, max_age=0)


@api.delete("/library/missions/<mission_id>")
def mission_delete(mission_id: str):
    origin = request.headers.get("Origin")
    if (
        request.headers.get("X-CameraQ-Action") != "delete-mission"
        or request.headers.get("Sec-Fetch-Site") not in (None, "same-origin")
        or (origin is not None and origin != request.host_url.rstrip("/"))
    ):
        raise CameraQError("cross_origin_request", "Mission deletion requires a same-origin request.", 403)
    return success(services().capture.delete_library_mission(mission_id))


@api.get("/captures/<mission_id>/<filename>/thumbnail")
def capture_thumbnail(mission_id: str, filename: str):
    image_path = services().storage.capture_path(mission_id, filename)
    with Image.open(image_path) as source:
        image = source.convert("RGB")
        image.thumbnail((480, 320))
        output = io.BytesIO()
        image.save(output, format="JPEG", quality=82)
    output.seek(0)
    response = send_file(output, mimetype="image/jpeg", max_age=0)
    response.headers["Cache-Control"] = "no-store"
    return response


@api.get("/captures/<mission_id>/<filename>/download")
def capture_download(mission_id: str, filename: str):
    image_path = services().storage.capture_path(mission_id, filename)
    return send_file(
        image_path,
        mimetype="image/jpeg",
        as_attachment=True,
        download_name=filename,
        conditional=True,
    )


@api.delete("/captures/<mission_id>/<filename>")
def capture_delete(mission_id: str, filename: str):
    return success(services().storage.delete_capture(mission_id, filename))


@api.get("/videos/<mission_id>/<filename>")
def video_stream(mission_id: str, filename: str):
    video_path = services().storage.video_path(mission_id, filename)
    return send_file(
        video_path,
        mimetype="video/mp4",
        conditional=True,
        max_age=0,
    )


@api.get("/videos/<mission_id>/<filename>/download")
def video_download(mission_id: str, filename: str):
    video_path = services().storage.video_path(mission_id, filename)
    return send_file(
        video_path,
        mimetype="video/mp4",
        as_attachment=True,
        download_name=filename,
        conditional=True,
    )


@api.get("/system/status")
def system_status():
    return success(services().system.status())


@api.get("/logs")
def logs():
    raw_limit = request.args.get("limit", "200")
    try:
        limit = int(raw_limit)
    except ValueError as exc:
        raise CameraQError("invalid_limit", "Log limit must be an integer.", 400) from exc
    if not 1 <= limit <= 1000:
        raise CameraQError("invalid_limit", "Log limit must be between 1 and 1000.", 400)
    entries = services().logging.recent(limit)
    cursor = request.args.get("after")
    if cursor is None:
        return success(entries)
    # An unknown cursor means rotation, a restart, or a long absence.
    for index in range(len(entries) - 1, -1, -1):
        if entries[index]["id"] == cursor:
            return success({"reset": False, "entries": entries[index + 1:]})
    return success({"reset": True, "entries": entries})


@api.get("/logs/full")
@api.get("/logs/download")
def persisted_log():
    log = services().logging
    download = request.path.endswith("/download")
    stamp = datetime.now().astimezone().strftime("%Y-%m-%d_%H%M%S%z")
    disposition = "attachment" if download else "inline"

    def chunks():
        buffer = bytearray()
        for line in log.persisted():
            buffer.extend(line.encode("utf-8"))
            if len(buffer) >= 65536:
                yield bytes(buffer)
                buffer.clear()
        if buffer:
            yield bytes(buffer)

    return Response(chunks(), mimetype="text/plain", headers={
        "Content-Disposition": f'{disposition}; filename="cameraq-{stamp}.txt"',
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; sandbox",
    })


@api.post("/logs/clear-view")
def clear_logs():
    services().logging.clear_view()
    return success()
