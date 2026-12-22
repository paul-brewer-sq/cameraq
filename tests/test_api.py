from __future__ import annotations

import json
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from cameraq.app import create_app
from conftest import SuccessfulFFmpegProcess


@pytest.fixture
def app(tmp_path: Path, config_data: dict, monkeypatch):
    monkeypatch.setattr(
        "cameraq.capture.preview_video.shutil.which",
        lambda _name: "/usr/bin/ffmpeg",
    )
    monkeypatch.setattr(
        "cameraq.capture.preview_video.subprocess.Popen",
        SuccessfulFFmpegProcess,
    )
    config_path = tmp_path / "config" / "cameraq.json"
    config_path.parent.mkdir()
    config_path.write_text(json.dumps(config_data), encoding="utf-8")
    application = create_app(
        project_root=tmp_path,
        config_path=config_path,
        backend_override="mock",
    )
    application.config.update(TESTING=True)
    yield application
    application.extensions["cameraq_services"].shutdown()


@pytest.fixture
def client(app):
    return app.test_client()


def assert_success(response, status: int = 200):
    assert response.status_code == status, response.get_data(as_text=True)
    payload = response.get_json()
    assert payload["ok"] is True
    return payload["data"]


def test_status_and_camera_endpoints_report_backend_state(client) -> None:
    status = assert_success(client.get("/api/status"))
    camera = assert_success(client.get("/api/camera/status"))

    assert status["camera"] == camera
    assert status["storage"]["supported"]
    assert status["timelapse"]["state"] == "not_started"
    assert status["camera_state"] == "idle"
    assert camera["available"] is True
    assert camera["backend"] == "mock"


@pytest.mark.parametrize("path", ["/", "/library", "/settings", "/help"])
def test_ui_documents_are_not_cached_across_deployments(client, path) -> None:
    response = client.get(path)

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"


def test_production_app_registers_media_endpoint_once_at_expected_path(
    app, client
) -> None:
    media_rules = [
        rule
        for rule in app.url_map.iter_rules()
        if rule.endpoint == "api.media_library"
    ]

    assert len(media_rules) == 1
    assert media_rules[0].rule == "/api/media"
    assert "GET" in media_rules[0].methods
    assert not any(rule.rule == "/api/api/media" for rule in app.url_map.iter_rules())

    response = client.get("/api/media")
    assert response.status_code == 200
    assert response.content_type == "application/json"
    assert response.get_json() == {"ok": True, "data": []}


def test_active_mission_endpoints(client) -> None:
    assert assert_success(client.get("/api/missions/active")) is None

    created = assert_success(client.post("/api/missions", json={"name": "Field Test"}), 201)
    active = assert_success(client.get("/api/missions/active"))

    assert created["mission_id"].endswith("_field-test")
    assert active["mission_id"] == created["mission_id"]


def test_still_capture_auto_creates_mission(client, app) -> None:
    first = assert_success(client.post("/api/camera/capture"), 201)
    second = assert_success(client.post("/api/camera/capture"), 201)

    assert first["mission_id"] != second["mission_id"]
    assert first["mission_path"] != second["mission_path"]
    assert first["frame_number"] == second["frame_number"] == 1
    assert (app.extensions["cameraq_services"].config.project_root / first["path"]).is_file()
    assert (app.extensions["cameraq_services"].config.project_root / second["path"]).is_file()


def test_still_capture_api_accepts_manual_exposure_and_restores_auto(client, app) -> None:
    result = assert_success(
        client.post("/api/camera/capture", json={"exposure_time_seconds": 3.5}),
        201,
    )
    active = assert_success(client.get("/api/missions/active"))
    camera = assert_success(client.get("/api/camera/status"))

    assert result["exposure_time_seconds"] == 3.5
    assert active["exposure_time_seconds"] == 3.5
    assert active["capture_settings"]["exposure_time_seconds"] == 3.5
    assert camera["exposure_time_seconds"] == 0


@pytest.mark.parametrize("exposure_time_seconds", [0, 1, 2])
def test_saved_exposure_can_capture_still_with_shorter_interval(
    client, exposure_time_seconds: float
) -> None:
    saved = assert_success(
        client.put(
            "/api/config/timelapse",
            json={
                "interval_seconds": 0.1,
                "exposure_time_seconds": exposure_time_seconds,
            },
        )
    )
    result = assert_success(client.post("/api/camera/capture"), 201)

    assert saved["timelapse"]["interval_seconds"] == 0.1
    assert saved["timelapse"]["exposure_time_seconds"] == exposure_time_seconds
    assert result["exposure_time_seconds"] == exposure_time_seconds


def test_timelapse_api_rejects_exposure_longer_than_interval_at_start(client) -> None:
    assert_success(
        client.put(
            "/api/config/timelapse",
            json={"interval_seconds": 0.1, "exposure_time_seconds": 2},
        )
    )

    response = client.post("/api/timelapse/start", json={"frame_count": 1})

    assert response.status_code == 400
    assert response.get_json()["error"]["message"] == (
        "Timelapse Capture Interval must be greater than or equal to Exposure Time."
    )


def test_still_capture_api_rejects_invalid_exposure(client) -> None:
    response = client.post(
        "/api/camera/capture",
        json={"exposure_time_seconds": -1},
    )

    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "invalid_configuration"


def test_preview_stream_returns_mjpeg_frame(client) -> None:
    assert_success(client.post("/api/camera/preview/start"))
    response = client.get("/api/camera/preview/stream", buffered=False)
    first_chunk = next(response.response)
    response.close()
    stopped = assert_success(client.post("/api/camera/preview/stop"))

    assert response.status_code == 200
    assert response.mimetype == "multipart/x-mixed-replace"
    assert first_chunk.startswith(b"--frame\r\nContent-Type: image/jpeg")
    headers, body = first_chunk.split(b"\r\n\r\n", 1)
    assert body.endswith(b"\xff\xd9\r\n--frame\r\n")
    assert int(headers.split(b"Content-Length: ")[1]) == len(body.removesuffix(b"\r\n--frame\r\n"))
    assert stopped["preview_active"] is False


def test_configuration_validation_uses_error_envelope(client) -> None:
    response = client.put("/api/config/orientation", json={"rotation": 45})

    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "invalid_configuration"


def test_configuration_changes_update_active_mission_metadata(client) -> None:
    assert_success(client.post("/api/missions", json={"name": "settings"}), 201)

    assert_success(client.put("/api/config/orientation", json={"rotation": 180}))
    assert_success(client.put("/api/config/timelapse", json={"interval_seconds": 4}))
    active = assert_success(client.get("/api/missions/active"))

    assert active["orientation"]["rotation"] == 180
    assert active["capture_settings"]["interval_seconds"] == 4.0


def test_timelapse_api_completes_in_background(client) -> None:
    started = assert_success(
        client.post(
            "/api/timelapse/start",
            json={"mission_name": "API run", "interval_seconds": 0.1, "frame_count": 2},
        ),
        201,
    )
    deadline = time.monotonic() + 3
    terminal = started
    while terminal["state"] in {"running", "recovering_camera", "stopping", "generating_preview"} and time.monotonic() < deadline:
        time.sleep(0.02)
        terminal = assert_success(client.get("/api/timelapse/status"))

    assert started["state"] == "running"
    assert terminal["state"] == "completed"
    assert terminal["frames_captured"] == 2


def test_stop_api_is_a_noop_when_no_timelapse_is_running(client) -> None:
    before = assert_success(client.get("/api/timelapse/status"))
    stopped = assert_success(client.post("/api/timelapse/stop"))

    assert before["state"] == stopped["state"] == "not_started"
    assert stopped["mission_id"] is None


def test_live_exposure_api_reports_and_updates_running_mission(
    client,
    app,
) -> None:
    started = assert_success(
        client.post(
            "/api/timelapse/start",
            json={
                "mission_name": "Sunset_2026-07-26",
                "interval_seconds": 60,
                "frame_count": 10,
                "exposure_time_seconds": 0,
            },
        ),
        201,
    )
    mission_root = app.extensions["cameraq_services"].config.project_root / "data/missions"
    original_folders = sorted(path.name for path in mission_root.iterdir())

    current = assert_success(client.get("/api/timelapse/exposure"))
    manual_five = assert_success(
        client.put(
            "/api/timelapse/exposure",
            json={"exposure_time_seconds": 5},
        )
    )
    manual_ten = assert_success(
        client.put(
            "/api/timelapse/exposure",
            json={"exposure_time_seconds": 10},
        )
    )
    automatic = assert_success(
        client.put(
            "/api/timelapse/exposure",
            json={"exposure_time_seconds": 0},
        )
    )
    status = assert_success(client.get("/api/timelapse/status"))
    metadata = assert_success(client.get("/api/missions/active"))
    logs = assert_success(client.get("/api/logs?limit=50"))

    assert current["mode"] == "auto"
    assert current["mission_name"] == "Sunset_2026-07-26"
    assert manual_five["exposure_time_seconds"] == 5
    assert manual_ten["exposure_time_seconds"] == 10
    assert automatic["mode"] == "auto"
    assert status["mission_id"] == started["mission_id"]
    assert status["exposure_time_seconds"] == 0
    assert metadata["mission_id"] == started["mission_id"]
    assert metadata["exposure_time_seconds"] == 0
    assert metadata["capture_settings"]["exposure_time_seconds"] == 0
    assert [
        (entry["old"], entry["new"], entry["command"])
        for entry in metadata["exposure_changes"]
    ] == [
        ("auto", 5.0, "cameraq exposure 5"),
        (5.0, 10.0, "cameraq exposure 10"),
        (10.0, "auto", "cameraq exposure auto"),
    ]
    assert sorted(path.name for path in mission_root.iterdir()) == original_folders
    messages = [entry["message"] for entry in logs]
    assert any(
        "Exposure changed: Auto -> 5.0 s. User: cameraq exposure 5."
        in message
        for message in messages
    )
    assert any(
        "Exposure changed: 5.0 s -> 10.0 s. User: cameraq exposure 10."
        in message
        for message in messages
    )

    assert_success(client.post("/api/timelapse/stop"))


def test_live_exposure_api_rejects_missing_mission_and_invalid_values(client) -> None:
    no_mission = client.put(
        "/api/timelapse/exposure",
        json={"exposure_time_seconds": 5},
    )
    invalid = client.put(
        "/api/timelapse/exposure",
        json={"exposure_time_seconds": -1},
    )
    missing = client.put("/api/timelapse/exposure", json={})

    assert no_mission.status_code == 409
    assert no_mission.get_json()["error"] == {
        "code": "no_active_mission",
        "message": "No active mission.",
    }
    assert invalid.status_code == 400
    assert invalid.get_json()["error"]["code"] == "invalid_exposure"
    assert missing.status_code == 400
    assert missing.get_json()["error"]["code"] == "invalid_exposure"


def test_unknown_fields_and_log_limit_are_rejected(client) -> None:
    unknown = client.put("/api/config/image", json={"exposure": "auto"})
    limit = client.get("/api/logs?limit=lots")

    assert unknown.status_code == 400
    assert unknown.get_json()["error"]["code"] == "unknown_fields"
    assert limit.status_code == 400
    assert limit.get_json()["error"]["code"] == "invalid_limit"


def test_primary_controls_are_stateful_and_capture_remains_momentary(client) -> None:
    html = client.get("/").get_data(as_text=True)
    controls = html.split('<div class="primary-controls"', 1)[1].split(
        '<section id="capture-panel"', 1
    )[0]
    css = client.get("/static/styles.css").get_data(as_text=True)
    javascript = client.get("/static/app.js").get_data(as_text=True)

    assert 'id="preview-toggle"' in controls
    assert "<span>Start Preview</span>" in controls
    assert 'id="capture-still"' in controls
    assert 'id="timelapse-toggle"' in controls
    assert "<span>Begin Timelapse</span>" in controls
    assert 'id="timelapse-stop"' in controls
    assert ">Stop Timelapse</button>" in controls
    assert 'id="start-preview"' not in controls
    assert 'id="stop-preview"' not in controls
    assert 'id="start-timelapse"' not in controls
    assert 'id="stop-timelapse"' not in controls
    assert ".button.start-action" in css
    assert ".button.stop-action" in css
    assert ".button.state-running" in css
    assert '"Cancel Scheduled Mission"' in javascript
    assert '"Begin Timelapse"' in javascript
    assert '"New Mission"' not in javascript
    assert "ui.missionForm" not in javascript


def test_primary_navigation_and_dedicated_settings_help_pages(client) -> None:
    controls = client.get("/").get_data(as_text=True)
    settings = client.get("/settings").get_data(as_text=True)
    help_page = client.get("/help").get_data(as_text=True)
    settings_javascript = client.get("/static/settings.js").get_data(as_text=True)

    for html in (controls, settings, help_page):
        assert 'href="/"' in html
        assert 'href="/library"' in html
        assert 'href="/settings"' in html
        assert 'href="/help"' in html

    assert 'id="mission-form"' not in controls
    assert 'id="image-form"' not in controls
    assert 'id="orientation-form"' not in controls
    assert 'id="image-form"' in settings
    assert 'id="orientation-form"' in settings
    assert 'id="camera-diagnostics-heading"' in settings
    assert 'id="system-diagnostics-heading"' in settings
    assert "/api/config/image" in settings_javascript
    assert "/api/config/orientation" in settings_javascript
    assert "Quick start" in help_page
    assert "Schedule on the appliance" in help_page


def test_redesigned_preview_preserves_full_frame_and_shows_capture_metadata(client) -> None:
    html = client.get("/").get_data(as_text=True)
    css = client.get("/static/styles.css").get_data(as_text=True)
    javascript = client.get("/static/app.js").get_data(as_text=True)

    assert 'id="preview-resolution"' in html
    assert 'id="jpeg-quality-label"' in html
    assert "object-fit: contain" in css
    assert "previewFrame.style.aspectRatio" in javascript
    assert "camera.configured_resolution" in javascript
    assert "config.image.jpeg_quality" in javascript


def test_rule_of_thirds_is_a_default_off_browser_preview_overlay(client) -> None:
    html = client.get("/").get_data(as_text=True)
    css = client.get("/static/styles.css").get_data(as_text=True)
    javascript = client.get("/static/app.js").get_data(as_text=True)

    assert 'data-preview-overlay="rule-of-thirds" hidden' in html
    assert 'data-preview-overlay-toggle="rule-of-thirds"' in html
    assert 'id="rule-of-thirds-toggle"' in html
    assert 'aria-pressed="false"' in html
    assert 'id="preview-refresh"' in html
    assert ".preview-overlays" in css
    assert "pointer-events: none" in css
    assert ".overlay-line.one-third.vertical" in css
    assert ".overlay-line.two-thirds.horizontal" in css
    assert "setPreviewOverlay" in javascript
    assert "syncPreviewOverlayBounds" in javascript
    assert "preview_resolution" in javascript
    assert "ResizeObserver" in javascript


def test_capture_still_sends_the_displayed_exposure_time(client) -> None:
    javascript = client.get("/static/app.js").get_data(as_text=True)

    assert 'body: { exposure_time_seconds: exposure }' in javascript
    assert '"Still image captured with auto exposure"' in javascript


def test_ui_commits_validated_configuration_before_timelapse_start(client) -> None:
    javascript = client.get("/static/app.js").get_data(as_text=True)
    message = "Timelapse Capture Interval must be greater than or equal to Exposure Time."

    assert "function captureSettingsValidationMessage" in javascript
    assert "function validateCaptureSettings" in javascript
    assert "function validateTimelapseStart" in javascript
    assert javascript.count(message) == 1
    assert "if (!validateCaptureSettings()) return;" in javascript
    assert "if (!validateTimelapseStart()) return;" in javascript


def test_mission_duration_inputs_replace_editable_frame_count(client) -> None:
    html = client.get("/").get_data(as_text=True)
    javascript = client.get("/static/app.js").get_data(as_text=True)

    assert 'id="duration-hours"' in html
    assert 'id="duration-minutes"' in html
    assert 'id="estimated-frames"' in html
    assert 'id="estimated-capture-duration"' in html
    assert 'id="estimated-video-duration"' in html
    assert 'id="frame-count"' not in html
    assert "updateMissionEstimates" in javascript
    assert "preview at 30 fps" in javascript


def test_ui_uses_authoritative_time_progress_and_completion_fields(client) -> None:
    html = client.get("/").get_data(as_text=True)
    javascript = client.get("/static/app.js").get_data(as_text=True)

    for field_id in (
        "job-estimated-frames",
        "job-stop-at",
        "job-actual-start",
        "job-completed-at",
        "job-requested-duration",
        "job-actual-duration",
        "job-skipped-slots",
        "job-completion-reason",
    ):
        assert f'id="{field_id}"' in html
    assert "Number(job.progress_percent || 0)" in javascript
    assert "job.estimated_completion_at ? ui.jobStopAt.textContent" in javascript
    assert 'type="datetime-local"' not in html
    assert 'type="date"' not in html
    for mode in ("now", "delay", "time_of_day"):
        assert f'value="{mode}"' in html
    assert "completionReasonLabel(job.completion_reason)" in javascript
    assert "job.frames_captured / job.total_frames" not in javascript


def test_duration_api_calculates_frames_and_rejects_invalid_components(client) -> None:
    started = assert_success(
        client.post(
            "/api/timelapse/start",
            json={
                "interval_seconds": 60,
                "duration_hours": 0,
                "duration_minutes": 1,
                "exposure_time_seconds": 0,
            },
        ),
        201,
    )
    assert started["total_frames"] == 1
    assert started["requested_duration_seconds"] == 60

    assert_success(client.post("/api/timelapse/stop"))
    deadline = time.monotonic() + 2
    while assert_success(client.get("/api/timelapse/status"))["state"] in {
        "running",
        "stopping",
    } and time.monotonic() < deadline:
        time.sleep(0.01)
    assert_success(client.post("/api/missions", json={"name": "next"}), 201)

    zero = client.post(
        "/api/timelapse/start",
        json={"interval_seconds": 20, "duration_hours": 0, "duration_minutes": 0},
    )
    invalid_minutes = client.post(
        "/api/timelapse/start",
        json={"interval_seconds": 20, "duration_hours": 0, "duration_minutes": 60},
    )

    assert zero.status_code == 400
    assert zero.get_json()["error"]["message"] == "Mission Duration must be greater than zero."
    assert invalid_minutes.status_code == 400
    assert "between 0 and 59" in invalid_minutes.get_json()["error"]["message"]


def test_preview_state_restores_and_synchronizes_across_clients(app) -> None:
    first = app.test_client()
    refreshed = app.test_client()

    assert_success(first.post("/api/camera/preview/start"))
    refreshed_camera = assert_success(refreshed.get("/api/camera/status"))
    refreshed_summary = assert_success(refreshed.get("/api/status"))

    assert refreshed_camera["preview_active"] is True
    assert refreshed_summary["preview_active"] is True

    assert_success(refreshed.post("/api/camera/preview/stop"))
    assert assert_success(first.get("/api/camera/status"))["preview_active"] is False


def test_preview_and_timelapse_states_are_independent_across_clients(app) -> None:
    first = app.test_client()
    second = app.test_client()

    assert_success(first.post("/api/camera/preview/start"))
    started = assert_success(
        first.post(
            "/api/timelapse/start",
            json={"interval_seconds": 60, "frame_count": 10},
        ),
        201,
    )
    synchronized = assert_success(second.get("/api/status"))
    assert started["state"] == "running"
    assert synchronized["preview_active"] is True
    assert synchronized["timelapse"]["state"] == "running"
    assert synchronized["timelapse"]["estimated_completion_at"] == started["estimated_completion_at"]
    assert synchronized["timelapse"]["remaining_seconds"] >= 0

    assert_success(second.post("/api/camera/preview/stop"))
    still_running = assert_success(first.get("/api/status"))
    assert still_running["preview_active"] is False
    assert still_running["timelapse"]["state"] == "running"

    assert_success(second.post("/api/camera/preview/start"))
    both_active = assert_success(first.get("/api/status"))
    assert both_active["preview_active"] is True
    assert both_active["timelapse"]["state"] == "running"

    assert_success(first.post("/api/timelapse/stop"))
    deadline = time.monotonic() + 2
    terminal = assert_success(second.get("/api/timelapse/status"))
    while terminal["state"] in {
        "running",
        "recovering_camera",
        "stopping",
        "generating_preview",
    } and time.monotonic() < deadline:
        time.sleep(0.01)
        terminal = assert_success(second.get("/api/timelapse/status"))
    assert terminal["state"] == "completed"
    assert terminal["completion_reason"] == "user_stopped"
    assert terminal["completed_early"] is True
    assert assert_success(first.get("/api/camera/status"))["preview_active"] is True


def test_scheduled_state_restores_across_browser_clients_and_can_be_cancelled(app) -> None:
    first = app.test_client()
    refreshed = app.test_client()
    future = datetime.now().astimezone() + timedelta(minutes=5)

    scheduled = assert_success(
        first.post(
            "/api/timelapse/start",
            json={
                "interval_seconds": 20,
                "duration_hours": 0,
                "duration_minutes": 40,
                "exposure_time_seconds": 2,
                "scheduled_start_at": future.isoformat(),
            },
        ),
        201,
    )
    restored = assert_success(refreshed.get("/api/timelapse/status"))
    duplicate = refreshed.post(
        "/api/timelapse/start", json={"interval_seconds": 1, "frame_count": 1}
    )

    assert scheduled["state"] == "scheduled"
    assert scheduled["total_frames"] == 120
    assert scheduled["requested_duration_seconds"] == 2400
    assert scheduled["capture_span_seconds"] == 2380
    assert scheduled["estimated_video_duration_seconds"] == 12
    assert restored["mission_id"] == scheduled["mission_id"]
    assert restored["state"] == "scheduled"
    assert restored["scheduled_start_at"] == scheduled["scheduled_start_at"]
    assert restored["local_timezone"]
    assert restored["server_time"]
    assert restored["starts_in_seconds"] > 0
    assert duplicate.status_code == 409
    assert_success(refreshed.post("/api/timelapse/stop"))
    assert assert_success(first.get("/api/timelapse/status"))["state"] == "cancelled"


def test_status_bar_maps_backend_mission_states_and_countdown_transition(client) -> None:
    html = client.get("/").get_data(as_text=True)
    javascript = client.get("/static/app.js").get_data(as_text=True)

    assert 'id="mission-badge"' in html
    assert 'id="job-starts-in"' in html
    for state, label in (
        ("not_started", "Idle"),
        ("scheduled", "Scheduled"),
        ("running", "Capturing"),
        ("recovering_camera", "Recovering Camera"),
        ("generating_preview", "Generating Preview"),
        ("completed", "Completed"),
        ("failed", "Failed"),
    ):
        assert f'{state}: {{ label: "{label}"' in javascript
    assert 'ui.jobStartsIn.textContent = "Starting…"' in javascript
    assert "pollFast();" in javascript
    assert 'setInterval(() => runUiUpdate("updateScheduledCountdown"' in javascript
    assert "Frame capture is complete." in javascript
    assert "Original JPEG frames remain available." in javascript
    assert "Camera Timeout Detected" in javascript
    assert "Partial preview available" in javascript
    assert "Any capture already in progress is finishing safely." in javascript
    assert 'return { label: "Completed Early"' in javascript
    assert 'job?.state === "stopping"' in javascript
    assert 'ui.timelapseStop.disabled = state.pending.has("timelapse") || job?.state === "stopping"' in javascript


def test_past_scheduled_start_returns_friendly_validation_error(client) -> None:
    past = datetime.now().astimezone() - timedelta(minutes=1)

    response = client.post(
        "/api/timelapse/start",
        json={
            "interval_seconds": 5,
            "frame_count": 2,
            "scheduled_start_at": past.isoformat(),
        },
    )

    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "scheduled_start_not_future"
    assert "Raspberry Pi local clock" in response.get_json()["error"]["message"]


def test_capture_library_lists_downloads_thumbnails_and_deletes_original(client, app) -> None:
    captured = assert_success(
        client.post("/api/camera/capture", json={"exposure_time_seconds": 0.5}),
        201,
    )

    captures = assert_success(client.get("/api/captures"))
    item = captures[0]
    base = f"/api/captures/{item['mission_id']}/{item['filename']}"
    thumbnail = client.get(f"{base}/thumbnail")
    download = client.get(f"{base}/download")

    assert item["filename"] == "frame_000001.jpg"
    assert item["captured_at"]
    assert item["exposure_time_seconds"] == 0.5
    assert item["resolution"] == {"width": 640, "height": 480}
    assert item["size_bytes"] > 0
    assert thumbnail.status_code == 200
    assert thumbnail.mimetype == "image/jpeg"
    assert download.status_code == 200
    assert download.mimetype == "image/jpeg"
    assert "attachment" in download.headers["Content-Disposition"]

    deleted = assert_success(client.delete(base))
    assert deleted["deleted"] is True
    assert assert_success(client.get("/api/captures")) == []
    assert not (
        app.extensions["cameraq_services"].config.project_root / captured["path"]
    ).exists()


def test_media_library_lists_and_serves_stills_and_timelapse_videos(client) -> None:
    assert_success(client.post("/api/camera/capture"), 201)
    started = assert_success(
        client.post(
            "/api/timelapse/start",
            json={"interval_seconds": 0.1, "frame_count": 2},
        ),
        201,
    )
    deadline = time.monotonic() + 3
    status = started
    while status["state"] in {
        "running",
        "recovering_camera",
        "stopping",
        "generating_preview",
    } and time.monotonic() < deadline:
        time.sleep(0.01)
        status = assert_success(client.get("/api/timelapse/status"))

    items = assert_success(client.get("/api/media"))
    assert {item["media_type"] for item in items} == {"still", "video"}
    video = next(item for item in items if item["media_type"] == "video")
    assert video["title"] == "Timelapse Preview"
    assert video["resolution"] == {"width": 1920, "height": 1080}
    assert video["size_bytes"] > 0

    base = f"/api/videos/{video['mission_id']}/{video['filename']}"
    streamed = client.get(base)
    ranged = client.get(base, headers={"Range": "bytes=0-7"})
    downloaded = client.get(f"{base}/download")
    assert streamed.status_code == 200
    assert streamed.mimetype == "video/mp4"
    assert ranged.status_code == 206
    assert ranged.headers["Accept-Ranges"] == "bytes"
    assert downloaded.status_code == 200
    assert downloaded.mimetype == "video/mp4"
    assert "attachment" in downloaded.headers["Content-Disposition"]


def test_media_endpoint_lists_still_from_legacy_metadata(client, app) -> None:
    captured = assert_success(client.post("/api/camera/capture"), 201)
    root = app.extensions["cameraq_services"].config.project_root
    metadata_path = root / captured["mission_path"] / "mission.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    metadata["schema_version"] = 3
    for field in (
        "frame_capture_completed",
        "frame_capture_completed_at",
        "preview_video_state",
        "preview_video_filename",
        "preview_video_path",
        "preview_video_encoding_started_at",
        "preview_video_encoding_completed_at",
        "preview_video_error",
    ):
        metadata.pop(field, None)
    metadata_path.write_text(json.dumps(metadata), encoding="utf-8")

    items = assert_success(client.get("/api/media"))

    assert len(items) == 1
    assert items[0]["mission_id"] == captured["mission_id"]
    assert items[0]["media_type"] == "still"


def test_media_endpoint_excludes_incomplete_and_failed_preview_files(
    client, app
) -> None:
    storage = app.extensions["cameraq_services"].storage
    common = {
        "mission_type": "timelapse",
        "camera": {"model": "Mock Camera", "resolution": {"width": 640, "height": 480}},
        "image_settings": {"width": 640, "height": 480},
        "orientation": {"rotation": 0},
        "capture_settings": {"interval_seconds": 1, "frame_count": 1},
    }
    processing = storage.create_mission("processing", **common)
    processing_path = storage.preview_video_path(processing["mission_id"])
    processing_path.write_bytes(b"partial mp4 output")
    storage.update_active(
        status="generating_preview",
        frame_capture_completed=True,
        preview_video_state="processing",
    )

    failed = storage.create_mission("failed-preview", **common)
    failed_path = storage.preview_video_path(failed["mission_id"])
    failed_path.write_bytes(b"\x00\x00\x00\x18ftypisompartial")
    storage.update_active(
        status="completed",
        frame_capture_completed=True,
        preview_video_state="failed",
        preview_video_error="mock failure",
    )

    items = assert_success(client.get("/api/media"))

    assert not any(item["media_type"] == "video" for item in items)
    assert client.get(
        f"/api/videos/{processing['mission_id']}/preview_1080p.mp4"
    ).status_code == 404
    assert client.get(
        f"/api/videos/{failed['mission_id']}/preview_1080p.mp4"
    ).status_code == 404


def test_status_warns_when_capture_succeeds_but_preview_generation_fails(
    client, app
) -> None:
    app.extensions["cameraq_services"].capture._preview_video._ffmpeg_locator = (
        lambda _name: None
    )
    assert_success(
        client.post(
            "/api/timelapse/start",
            json={"interval_seconds": 0.1, "frame_count": 1},
        ),
        201,
    )
    deadline = time.monotonic() + 3
    status = assert_success(client.get("/api/timelapse/status"))
    while status["state"] in {
        "running",
        "recovering_camera",
        "stopping",
        "generating_preview",
    } and time.monotonic() < deadline:
        time.sleep(0.01)
        status = assert_success(client.get("/api/timelapse/status"))

    summary = assert_success(client.get("/api/status"))
    assert status["state"] == "completed"
    assert status["frame_capture_completed"] is True
    assert status["preview_video_state"] == "failed"
    assert any(
        warning["code"] == "preview_generation_failed"
        for warning in summary["warnings"]
    )


@pytest.mark.parametrize(
    "path",
    [
        "/api/videos/../preview_1080p.mp4",
        "/api/videos/not-a-mission/preview_1080p.mp4",
        "/api/videos/not-a-mission/other.mp4",
        "/api/videos/%2e%2e%2fetc/preview_1080p.mp4",
    ],
)
def test_video_routes_reject_invalid_or_traversal_paths(client, path: str) -> None:
    response = client.get(path)

    assert response.status_code == 404
    assert response.content_type == "application/json"
    assert response.get_json()["ok"] is False


def test_capture_library_page_uses_confirmation_and_original_only_actions(client) -> None:
    html = client.get("/library").get_data(as_text=True)
    javascript = client.get("/static/library.js").get_data(as_text=True)
    css = client.get("/static/styles.css").get_data(as_text=True)

    assert "Media Library" in html
    assert 'id="delete-mission-dialog"' in html
    assert "all original full-resolution images" in html
    assert 'href="/settings"' in html
    assert 'href="/help"' in html
    assert "Download Original" in javascript
    assert "Download Preview" in javascript
    assert "window.confirm" in javascript
    assert "zoom" not in html.lower()
    assert "formatCaptureTimestamp" in javascript
    assert "formatExposureSeconds" in javascript
    assert 'detail("Exposure", formatExposureSeconds(item.exposure_time_seconds))' in javascript
    assert "card.append(header, thumbnailFrame, content)" in javascript
    assert 'video.preload = "none"' in javascript
    assert '"Failed · partial"' in javascript
    assert 'await api("/api/library"' in javascript
    assert "title.textContent = item.filename" not in javascript
    assert "Thumbnail of ${item.filename}" not in javascript
    assert "Delete ${item.filename}" not in javascript
    assert ".capture-card-header" in css
    assert ".capture-exposure-badge" in css


def test_media_library_frontend_sanitizes_non_json_http_errors(client) -> None:
    javascript = client.get("/static/library.js").get_data(as_text=True)
    api_source = javascript.split("async function api", 1)[1].split(
        "function formatBytes", 1
    )[0]

    assert api_source.index("if (!response.ok)") < api_source.index(
        "response.json()"
    )
    assert 'response.headers.get("content-type")' in api_source
    assert "await response.text()" in api_source
    assert 'console.error("Media Library request failed"' in api_source
    assert "responseText.slice(0, 1000)" in api_source
    assert "`${failureContext} Server returned HTTP ${response.status}.`" in api_source
    assert '"Unable to load the Media Library."' in javascript
    assert 'await api("/api/library"' in javascript
    assert 'message.textContent = error.message' in javascript


def v2_plan(mode, **changes):
    return {
        "exposure_mode": mode, "lens_mm": 6, "interval_seconds": 45,
        "duration_seconds": 120, "scheduled_start_at": None,
        "exposure_time_seconds": 11 if mode == "manual" else 0,
        "nighttime_target_seconds": 15 if mode == "adaptive" else None,
        **changes,
    }


@pytest.mark.parametrize("mode", ["auto", "manual", "adaptive"])
def test_committed_plan_persists_and_isolated_running_telemetry(app, client, mode):
    from cameraq.config import ConfigService

    runtime = app.extensions["cameraq_services"]
    legacy = assert_success(client.get("/api/config"))["timelapse"]
    assert legacy["exposure_mode"] is None
    assert client.post("/api/timelapse/start", json={"committed": legacy}).status_code == 409
    plan = assert_success(client.put("/api/config/timelapse", json=v2_plan(mode)))["timelapse"]
    assert ConfigService(runtime.config.path, runtime.config.project_root).get().timelapse.to_dict() == plan
    assert assert_success(app.test_client().get("/api/config"))["timelapse"] == plan
    started = assert_success(client.post("/api/timelapse/start", json={"committed": plan}), 201)
    assert started["exposure_mode"] == mode
    assert started["adaptive_exposure"] == (mode == "adaptive")
    assert started["nighttime_target_seconds"] == plan["nighttime_target_seconds"]
    assert_success(client.put("/api/config/timelapse", json=v2_plan("manual", lens_mm=25)))
    assert runtime.storage.active()["capture_settings"] == plan
    folder = runtime.storage.root / started["mission_id"]
    filename = "adaptive-exposure.jsonl" if mode == "adaptive" else "exposure.jsonl"
    telemetry = folder / "logs" / filename
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and not (telemetry.exists() and telemetry.stat().st_size):
        time.sleep(0.01)
    row = json.loads(telemetry.read_text().splitlines()[0])
    assert row["exposure_mode"] == mode
    assert row["requested_exposure_seconds"] == plan["exposure_time_seconds"]
    assert row["actual_exposure_seconds"] is None and row["analogue_gain"] is None
    assert row["frame_number"] == 1 and row["slot_index"] == 0
    assert row["capture_processing_seconds"] >= 0
    assert 0 <= row["highlight_fraction"] <= 1
    assert 0 <= row["luminance"] <= 1
    assert_success(client.post("/api/timelapse/stop"))


def test_schedule_retains_saved_plan_and_rejects_stale_start(client):
    later = (datetime.now() + timedelta(hours=1)).isoformat(timespec="seconds")
    saved = assert_success(client.put(
        "/api/config/timelapse", json=v2_plan("adaptive", scheduled_start_at=later)
    ))["timelapse"]
    assert client.post("/api/timelapse/start", json={"committed": {}}).status_code == 409
    job = assert_success(client.post("/api/timelapse/start", json={"committed": saved}), 201)
    assert job["state"] == "scheduled"
    assert_success(client.put("/api/config/timelapse", json=v2_plan("auto")))
    assert assert_success(client.get("/api/missions/active"))["capture_settings"] == saved
    assert client.put("/api/config/image", json={"jpeg_quality": 80}).status_code == 409
    assert_success(client.post("/api/timelapse/stop"))


@pytest.mark.parametrize("invalid", [
    {"lens_mm": 7}, {"nighttime_target_seconds": 0}, {"nighttime_target_seconds": 46},
    {"interval_seconds": 30}, {"exposure_time_seconds": 2},
    {"scheduled_start_at": "2001-01-01T00:00"}, {"allow_skipped_slots": "yes"},
])
def test_invalid_v2_plan_keeps_previous_defaults(client, invalid):
    original = assert_success(client.get("/api/config"))
    assert client.put("/api/config/timelapse", json=v2_plan("adaptive", **invalid)).status_code == 400
    assert assert_success(client.get("/api/config")) == original


def test_acknowledged_tight_cadence_keeps_full_target(client):
    plan = v2_plan("adaptive", interval_seconds=30, allow_skipped_slots=True)
    saved = assert_success(client.put("/api/config/timelapse", json=plan))["timelapse"]
    assert saved["nighttime_target_seconds"] == 15
    assert saved["interval_seconds"] == 30


def test_v2_live_override_preserves_initial_plan_and_defaults(client):
    saved = assert_success(client.put("/api/config/timelapse", json=v2_plan("adaptive")))["timelapse"]
    job = assert_success(client.post("/api/timelapse/start", json={"mission_name": "Sunset"}), 201)
    assert job["adaptive_exposure"]
    assert_success(client.put("/api/timelapse/exposure", json={"exposure_time_seconds": 5}))
    live = assert_success(client.get("/api/timelapse/status"))
    assert live["exposure_mode"] == "manual"
    assert live["nighttime_target_seconds"] is None
    assert not live["adaptive_exposure"]
    mission = assert_success(client.get("/api/missions/active"))
    assert mission["initial_capture_settings"] == saved
    assert mission["capture_settings"]["exposure_time_seconds"] == 5
    assert assert_success(client.get("/api/config"))["timelapse"] == saved
    assert_success(client.post("/api/timelapse/stop"))


def test_v2_failed_replace_preserves_saved_config(app, client, monkeypatch):
    config = app.extensions["cameraq_services"].config
    saved = assert_success(client.put("/api/config/timelapse", json=v2_plan("manual")))
    original = config.path.read_bytes()

    def fail_replace(*args):
        raise OSError("simulated storage failure")

    with monkeypatch.context() as patch:
        patch.setattr("cameraq.config.os.replace", fail_replace)
        with pytest.raises(OSError):
            config.replace(config.propose_timelapse(v2_plan("auto")))
    assert config.get().to_dict() == saved
    assert config.path.read_bytes() == original


def test_persisted_log_endpoints_are_fixed_private_and_read_only(app, client):
    log = app.extensions["cameraq_services"].logging
    logger = log.get_logger("camera")
    logger.error("Timeout at frame 921\nTraceback (most recent call last):\n  File \"/home/name/cameraq/src/cameraq/camera/service.py\", line 241")
    logger.warning("Authorization: Bearer do-not-export")
    logger.info("password=hunter2")
    full = client.get("/api/logs/full?path=/etc/passwd")
    assert full.mimetype == "text/plain"
    assert full.headers["Content-Disposition"].startswith("inline")
    assert full.headers["X-Content-Type-Options"] == "nosniff"
    assert b"Timeout at frame 921\nTraceback" in full.data
    assert b"src/cameraq/camera/service.py" in full.data
    for secret in (b"/home/name", b"hunter2", b"do-not-export"):
        assert secret not in full.data
        assert secret not in client.get("/api/logs").data
    assert_success(client.post("/api/logs/clear-view"))
    downloaded = client.get("/api/logs/download")
    assert downloaded.headers["Content-Disposition"].startswith('attachment; filename="cameraq-')
    assert downloaded.data == full.data
    assert client.get("/api/logs/full/etc/passwd").status_code == 404


def test_log_cursor_delta_and_restart_are_memory_only(client, app, monkeypatch):
    log = app.extensions["cameraq_services"].logging
    monkeypatch.setattr(log, "persisted", lambda: pytest.fail("poll read disk history"))
    logger = log.get_logger("poll")
    logger.info("first")
    record = assert_success(client.get("/api/logs?limit=2"))[-1]
    url = "/api/logs?limit=2&after=" + record["id"]
    assert assert_success(client.get(url)) == {"reset": False, "entries": []}
    logger.warning("second\ntrace")
    delta = assert_success(client.get(url))
    assert not delta["reset"]
    assert [entry["message"] for entry in delta["entries"]] == ["second\ntrace"]
    logger.info("third")
    snapshot = assert_success(client.get(url))
    assert snapshot["reset"]
    assert snapshot["entries"] == assert_success(client.get("/api/logs?limit=2"))
    log.clear_view()
    assert assert_success(client.get(url)) == {"reset": True, "entries": []}


def test_status_available_while_camera_operation_is_busy(app):
    from concurrent.futures import ThreadPoolExecutor

    camera = app.extensions["cameraq_services"].camera
    with ThreadPoolExecutor(max_workers=1) as pool, camera._operation_lock:
        result = pool.submit(lambda: app.test_client().get("/api/status")).result(timeout=2)
        assert assert_success(result)["camera"]["available"]


@pytest.mark.parametrize("choice,wait", [
    ({"start_mode": "now"}, 0),
    ({"start_mode": "delay", "delay_hours": 1, "delay_minutes": 5}, 3900),
    ({"start_mode": "time_of_day", "time_of_day": "00:01"}, 89.75),
])
def test_arming_uses_pi_clock_and_reconnect_keeps_deadline(app, client, monkeypatch, choice, wait):
    runtime = app.extensions["cameraq_services"]
    now = datetime(2026, 12, 22, 23, 58, 30, 250000).astimezone()
    monkeypatch.setattr(runtime.capture, "_now_provider", lambda: now)
    estimate = assert_success(client.post("/api/timelapse/plan", json={**choice, "duration_seconds": 120}))
    assert estimate["start_label"].startswith("Tomorrow" if wait else "Today")
    assert estimate["finish_label"].startswith("Tomorrow")
    saved = assert_success(client.put("/api/config/timelapse", json=v2_plan("auto", **choice)))["timelapse"]
    assert saved["scheduled_start_at"] is None
    assert saved["start_mode"] == choice["start_mode"]
    assert runtime.storage.active() is None
    now += timedelta(minutes=1)
    job = assert_success(client.post("/api/timelapse/start", json={"committed": saved}), 201)
    start = now + timedelta(seconds=wait)
    assert datetime.fromisoformat(job["stop_at"]) == start + timedelta(seconds=120)
    if wait:
        assert job["state"] == "scheduled"
        assert datetime.fromisoformat(job["scheduled_start_at"]) == start
        assert job["start_label"].startswith("Tomorrow")
        assert job["finish_label"].startswith("Tomorrow")
        now += timedelta(seconds=40)
        other = app.test_client()
        restored = assert_success(other.get("/api/status"))["timelapse"]
        assert restored["start_label"].startswith("Today")
        for key in ("mission_id", "scheduled_start_at", "stop_at"):
            assert restored[key] == job[key]
        assert restored["starts_in_seconds"] == pytest.approx(wait - 40, abs=0.1)
        assert assert_success(other.post("/api/timelapse/stop"))["state"] == "cancelled"
    else:
        assert job["state"] == "running"
        assert datetime.fromisoformat(job["actual_start_at"]) == now
        client.post("/api/timelapse/stop")


@pytest.mark.parametrize("choice", [
    {"start_mode": "daily"}, {"start_mode": "delay"},
    {"start_mode": "delay", "delay_minutes": 60},
    {"start_mode": "delay", "delay_hours": -1},
    {"start_mode": "delay", "delay_hours": 1.5},
    {"start_mode": "delay", "delay_minutes": True},
    {"start_mode": "time_of_day", "time_of_day": "24:00"},
    {"start_mode": "time_of_day", "time_of_day": "12:60"},
    {"start_mode": "time_of_day", "time_of_day": "09:10:00"},
    {"start_mode": "time_of_day", "time_of_day": None},
    {"start_mode": "now", "time_of_day": "12:00"},
    {"start_mode": "now", "scheduled_start_at": "2028-01-01T10:00"},
])
def test_invalid_start_never_saves_or_arms(client, choice):
    original = assert_success(client.get("/api/config"))
    assert client.put("/api/config/timelapse", json=v2_plan("auto", **choice)).status_code == 400
    assert client.post("/api/timelapse/start", json=choice).status_code == 400
    assert assert_success(client.get("/api/config")) == original
    assert assert_success(client.get("/api/timelapse/status"))["state"] == "not_started"
