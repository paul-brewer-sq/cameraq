from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import time

from PIL import Image
import pytest

from cameraq.app import create_app
from cameraq.storage.library import PROTECTED_MISSION


ACTION = {"X-CameraQ-Action": "delete-mission", "Sec-Fetch-Site": "same-origin"}
MISSION = "2026-01-02_030405_disposable"
API = "/api/library/missions/"


@pytest.fixture
def app(tmp_path, config_data):
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config_data))
    app = create_app(project_root=tmp_path, config_path=path, backend_override="mock")
    app.testing = True
    yield app
    app.extensions["cameraq_services"].shutdown()


@pytest.fixture
def root(app):
    return app.extensions["cameraq_services"].storage.root


def mission(root, mission_id=MISSION, **fields):
    folder = root / mission_id
    (folder / "images").mkdir(parents=True)
    (folder / "logs").mkdir()
    metadata = {"mission_id": mission_id, "mission_type": "timelapse", "status": "completed", **fields}
    (folder / "mission.json").write_text(json.dumps(metadata))
    return folder


def frame(folder, index, color="red"):
    path = folder / "images" / f"frame_{index:06d}.jpg"
    Image.new("RGB", (128, 96), color).save(path)
    os.utime(path, (1200 + index * 30,) * 2)
    return path


@pytest.mark.skipif(not shutil.which("ffprobe") or not shutil.which("ffmpeg"), reason="Requires ffmpeg")
def test_catalog_uses_capture_metadata_and_actual_historical_video(app, root):
    folder = mission(
        root, started_at="2026-01-02T03:04:05-05:00", ended_at="2026-01-02T04:04:05-05:00",
        captured_frames=999, capture_settings={"interval_seconds": 15, "exposure_time_seconds": 11},
    )
    files = [frame(folder, index) for index in range(1, 4)]
    preview = folder / "timelapse_astro.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=160x120:r=8",
         "-t", "2", "-c:v", "mpeg4", str(preview)],
        check=True, timeout=10,
    )
    client = app.test_client()
    data = client.get("/api/library").json["data"]
    item, = data["items"]
    assert item["capture_duration"] == 3600
    assert item["frame_count"] == 3
    assert item["original_resolution"] == {"width": 128, "height": 96}
    assert item["video"] == {"codec": "mpeg4", "duration": 2, "fps": 8, "width": 160, "height": 120}
    assert item["requested_interval"] == 15 and item["effective_interval"] == 30
    assert item["exposure_mode"] == "Fixed" and item["exposure_seconds"] == 11
    assert item["skipped_slots"] is None
    assert data["summary"]["frame_count"] == 3
    assert data["summary"]["image_bytes"] == sum(path.stat().st_size for path in files)
    assert data["summary"]["video_bytes"] == preview.stat().st_size
    assert data["summary"]["mission_bytes"] == sum(path.stat().st_size for path in folder.rglob("*") if path.is_file())
    assert client.get(API + MISSION + "/preview", headers={"Range": "bytes=0-9"}).status_code == 206
    download = client.get(API + MISSION + "/preview/download")
    assert download.status_code == 200
    assert "attachment; filename=timelapse_astro.mp4" == download.headers["Content-Disposition"]


def test_thumbnail_is_middle_frame_cached_and_mission_folder_unchanged(app, root, monkeypatch):
    folder = mission(root)
    frame(folder, 1, "red")
    frame(folder, 2, "green")
    frame(folder, 3, "blue")
    before = sorted(folder.rglob("*"))
    client = app.test_client()
    response = client.get(API + MISSION + "/thumbnail")
    assert response.status_code == 200
    import io
    with Image.open(io.BytesIO(response.data)) as image:
        red, green, blue = image.getpixel((0, 0))
        assert green > red and green > blue
    def fail_open(*args, **kwargs):
        pytest.fail("Image should come from the thumbnail cache")
    monkeypatch.setattr(Image, "open", fail_open)
    assert client.get(API + MISSION + "/thumbnail").data == response.data
    assert sorted(folder.rglob("*")) == before


def test_deletion_updates_catalog_and_leaves_other_missions_intact(app, root):
    folder = mission(root)
    frame(folder, 1)
    (folder / "logs" / "adaptive-exposure.jsonl").write_text('{"actual_exposure_seconds":0.75}\n')
    (folder / "other.mp4").write_bytes(b"generated")
    protected = mission(root, PROTECTED_MISSION)
    client = app.test_client()
    before = client.get("/api/library").json["data"]
    assert before["summary"]["mission_count"] == 2
    assert client.get(API + MISSION + "/thumbnail").status_code == 200
    assert client.delete(API + MISSION, headers=ACTION).status_code == 200
    assert not folder.exists()
    assert protected.exists()
    assert client.get(API + MISSION + "/thumbnail").status_code == 404
    after = client.get("/api/library").json["data"]
    assert after["summary"]["mission_count"] == 1
    assert after["summary"]["frame_count"] == 0
    assert after["summary"]["video_bytes"] == 0


@pytest.mark.parametrize("status,preview", [
    ("active", None), ("scheduled", None), ("running", None),
    ("completed", "queued"), ("failed", "processing"),
])
def test_delete_blocks_capture_and_processing(app, root, status, preview):
    folder = mission(root, status=status, preview_video_state=preview)
    reply = app.test_client().delete(API + MISSION, headers=ACTION)
    assert reply.status_code == 409
    assert reply.json["error"]["code"] == "mission_busy"
    assert folder.is_dir()


def test_protection_and_origin(app, root):
    folder = mission(root, PROTECTED_MISSION)
    client = app.test_client()
    assert client.delete(API + PROTECTED_MISSION, headers=ACTION).json["error"]["code"] == "mission_protected"
    for headers in ({}, dict(ACTION, Origin="https://elsewhere.example"),
                    dict(ACTION, **{"Sec-Fetch-Site": "cross-site"})):
        assert client.delete(API + PROTECTED_MISSION, headers=headers).status_code == 403
    assert client.get("/api/library").json["data"]["items"][0]["deletion_hold"]
    assert folder.exists()


def test_delete_rejects_paths_and_symlinks(app, root, tmp_path):
    target = mission(tmp_path / "external")
    (root / MISSION).symlink_to(target, target_is_directory=True)
    client = app.test_client()
    assert client.delete(API + "%2e%2e", headers=ACTION).status_code == 404
    assert client.delete(API + "%2e%2e%2Fetc", headers=ACTION).status_code == 404
    assert client.delete(API + MISSION, headers=ACTION).status_code == 409
    (root / MISSION).unlink()
    folder = mission(root)
    (folder / "escape").symlink_to(target, target_is_directory=True)
    assert client.delete(API + MISSION, headers=ACTION).status_code == 409
    assert target.exists() and folder.exists()


def test_concurrent_deletion_commits_once(app, root):
    mission(root)
    def remove():
        return app.test_client().delete(API + MISSION, headers=ACTION).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = (pool.submit(remove) for _ in range(2))
        assert sorted([first.result(), second.result()]) == [200, 404]
    assert not (root / MISSION).exists()


GENERATE = {"X-CameraQ-Action": "generate-4k"}
UHD = API + MISSION + "/4k"


def test_generation_endpoint_removed_even_with_old_action_header(app, root):
    folder = mission(root, captured_frames=1)
    frame(folder, 1)
    client = app.test_client()
    assert client.post(UHD, headers=GENERATE).status_code == 404
    assert client.get(UHD + "/download").status_code == 404
    assert not list(folder.rglob("*4k*"))
    assert app.extensions["cameraq_services"].capture._preview_video._queue.empty()


@pytest.mark.parametrize("state", ["pending", "queued", "processing", "failed"])
def test_stale_4k_jobs_are_inert_and_archives_unchanged(app, root, state):
    folder = mission(root, captured_frames=1, uhd_state=state, uhd_error="legacy",
                     preview_video_state="completed")
    frame(folder, 1)
    (folder / "images/.viewing_4k.part").write_bytes(b"interrupted")
    before = {f: f.read_bytes() for f in folder.rglob("*") if f.is_file()}
    runtime = app.extensions["cameraq_services"]
    assert runtime.storage.interrupted_preview_missions() == []
    item, = app.test_client().get("/api/library").json["data"]["items"]
    assert item["deletion_hold"] is None and item["uhd"] is None
    assert not any(k.startswith("uhd_") for k in item)
    assert before == {f: f.read_bytes() for f in folder.rglob("*") if f.is_file()}


def test_legacy_verified_download_with_range_is_independent_of_preview(app, root, monkeypatch):
    folder = mission(root, captured_frames=3, uhd_state="completed")
    for i in range(1, 4):
        frame(folder, i)
    video = folder / "images/viewing_4k.mp4"
    video.write_bytes(b"preserved archive product")
    info = dict(frames=3, width=3840, height=2160, fps=30, codec="h264", duration=0.1)
    monkeypatch.setattr("cameraq.storage.library.media_info", lambda path, count: info)
    client = app.test_client()
    item, = client.get("/api/library").json["data"]["items"]
    assert item["uhd"]["width"] == 3840 and item["filename"] is None
    assert client.get(API + MISSION + "/preview").status_code == 404
    response = client.get(UHD + "/download", headers={"Range": "bytes=0-9"})
    assert response.status_code == 206 and response.data == video.read_bytes()[:10]
    response = client.get(UHD + "/download")
    assert "attachment" in response.headers["Content-Disposition"]
    assert response.data == video.read_bytes()
    video.unlink()
    video.symlink_to(folder / "mission.json")
    assert client.get(UHD + "/download").status_code == 404


@pytest.mark.skipif(not shutil.which("ffprobe") or not shutil.which("ffmpeg"), reason="Requires ffmpeg")
def test_completed_capture_encodes_only_preview_and_releases_camera(app, root, monkeypatch):
    runtime = app.extensions["cameraq_services"]
    worker = runtime.capture._preview_video
    launches = []

    def record_encoder(arguments, **kwargs):
        launches.append(arguments)
        assert arguments == worker.ffmpeg_arguments(shutil.which("ffmpeg"))
        return subprocess.Popen(arguments, **kwargs)

    monkeypatch.setattr(worker, "_process_factory", record_encoder)
    client = app.test_client()
    started = client.post("/api/timelapse/start", json={"interval_seconds": 0.3, "frame_count": 2})
    assert started.status_code == 201
    end = time.monotonic() + 15
    while time.monotonic() < end:
        status = client.get("/api/status").json["data"]
        if status["timelapse"]["state"] in {"completed", "failed"} and not worker._queue.unfinished_tasks:
            break
        time.sleep(.05)
    assert status["camera_state"] == "idle"
    assert status["timelapse"]["preview_video_state"] == "completed"
    assert len(launches) == 1 and worker._process is None and not worker._queue.unfinished_tasks
    item, = client.get("/api/library").json["data"]["items"]
    assert item["video"]["height"] == 1080 and item["uhd"] is None
    folder = root / item["mission_id"]
    metadata = json.loads((folder / "mission.json").read_text())
    assert not any(k.startswith("uhd") for k in metadata)
    assert [f.name for f in folder.rglob("*.mp4")] == ["preview_1080p.mp4"]
    url = API + item["mission_id"] + "/preview"
    assert client.get(url).data == client.get(url + "/download").data
