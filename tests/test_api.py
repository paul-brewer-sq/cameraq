from __future__ import annotations

import json
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from cameraq.app import create_app


@pytest.fixture
def app(tmp_path: Path, config_data: dict):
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

    assert status["camera_state"] == "idle"
    assert camera["available"] is True
    assert camera["backend"] == "mock"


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


def test_preview_stream_returns_mjpeg_frame(client) -> None:
    assert_success(client.post("/api/camera/preview/start"))
    response = client.get("/api/camera/preview/stream", buffered=False)
    first_chunk = next(response.response)
    response.close()
    stopped = assert_success(client.post("/api/camera/preview/stop"))

    assert response.status_code == 200
    assert response.mimetype == "multipart/x-mixed-replace"
    assert first_chunk.startswith(b"--frame\r\nContent-Type: image/jpeg")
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
    while terminal["state"] in {"running", "stopping"} and time.monotonic() < deadline:
        time.sleep(0.02)
        terminal = assert_success(client.get("/api/timelapse/status"))

    assert started["state"] == "running"
    assert terminal["state"] == "completed"
    assert terminal["frames_captured"] == 2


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
        '<div class="settings-grid">', 1
    )[0]
    css = client.get("/static/styles.css").get_data(as_text=True)
    javascript = client.get("/static/app.js").get_data(as_text=True)

    assert 'id="preview-toggle"' in controls
    assert ">Start Preview</button>" in controls
    assert 'id="capture-still"' in controls
    assert 'id="timelapse-toggle"' in controls
    assert ">Begin Time Lapse</button>" in controls
    assert 'id="timelapse-stop"' in controls
    assert ">Stop Time Lapse</button>" in controls
    assert 'id="start-preview"' not in controls
    assert 'id="stop-preview"' not in controls
    assert 'id="start-timelapse"' not in controls
    assert 'id="stop-timelapse"' not in controls
    assert ".button.state-inactive" in css
    assert "--danger-action-bg" in css
    assert "background: #a82f3a" not in css
    assert ".button.state-active" in css
    assert "background: #287b3c" in css
    assert '"Cancel Scheduled Mission"' in javascript
    assert '"New Mission"' in javascript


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

    deadline = time.monotonic() + 2
    while assert_success(client.get("/api/timelapse/status"))["state"] == "running" and time.monotonic() < deadline:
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
    while terminal["state"] in {"running", "stopping"} and time.monotonic() < deadline:
        time.sleep(0.01)
        terminal = assert_success(second.get("/api/timelapse/status"))
    assert terminal["state"] == "cancelled"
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
        ("not_started", "No Mission"),
        ("scheduled", "Scheduled"),
        ("running", "Running"),
        ("completed", "Completed"),
        ("failed", "Failed"),
    ):
        assert f'{state}: {{ label: "{label}"' in javascript
    assert 'ui.jobStartsIn.textContent = "Starting…"' in javascript
    assert "pollFast();" in javascript
    assert "setInterval(updateScheduledCountdown, 1000)" in javascript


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
    captured = assert_success(client.post("/api/camera/capture"), 201)

    captures = assert_success(client.get("/api/captures"))
    item = captures[0]
    base = f"/api/captures/{item['mission_id']}/{item['filename']}"
    thumbnail = client.get(f"{base}/thumbnail")
    download = client.get(f"{base}/download")

    assert item["filename"] == "frame_000001.jpg"
    assert item["captured_at"]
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


def test_capture_library_page_uses_confirmation_and_original_only_actions(client) -> None:
    html = client.get("/library").get_data(as_text=True)
    javascript = client.get("/static/library.js").get_data(as_text=True)

    assert "Capture Library" in html
    assert "Download Original" in javascript
    assert "window.confirm" in javascript
    assert "zoom" not in html.lower()
