from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess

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


def wait_uhd(app, state):
    import time
    end = time.monotonic() + 30
    while time.monotonic() < end:
        item = app.test_client().get("/api/library").json["data"]["items"][0]
        if item.get("uhd_state") == state:
            return item
        if item.get("uhd_state") == "failed":
            pytest.fail(item.get("uhd_error"))
        time.sleep(.1)
    pytest.fail(str(item))


@pytest.mark.skipif(not shutil.which("ffprobe") or not shutil.which("ffmpeg"), reason="Requires ffmpeg")
def test_uhd_manual_retry_duplicate_guard_and_download(app, root, monkeypatch):
    folder = mission(root, captured_frames=3, preview_video_state="completed")
    pictures = [frame(folder, i) for i in (1, 2, 3)]
    originals = [p.read_bytes() for p in pictures]
    preview = folder / "images/preview_1080p.mp4"
    preview.write_bytes(b"existing preview")
    client = app.test_client()
    worker = app.extensions["cameraq_services"].capture._preview_video
    assert client.get(UHD + "/download").status_code == 404
    assert client.post(UHD).status_code == 403
    with monkeypatch.context() as patch:
        patch.setattr(worker, "_ffmpeg_locator", lambda name: None)
        assert client.post(UHD, headers=GENERATE).status_code == 202
        assert "FFmpeg" in wait_uhd(app, "failed")["uhd_error"]
    worker.suspend_for_capture()
    for _ in range(2):
        assert client.post(UHD, headers=GENERATE).status_code == 202
    assert wait_uhd(app, "queued")["uhd_paused"]
    assert client.delete(API + MISSION, headers=ACTION).status_code == 409
    assert worker._queue.unfinished_tasks == 1
    worker.resume_after_capture()
    item = wait_uhd(app, "completed")
    assert item["filename"] == preview.name
    assert item["uhd"]["frames"] == 3 and item["uhd"]["width"] == 3840
    assert item["uhd"]["height"] == 2160 and item["uhd"]["fps"] == 30
    assert item["uhd"]["codec"] == "h264"
    assert not item["deletion_hold"]
    assert client.get(UHD + "/download", headers={"Range": "bytes=0-9"}).status_code == 206
    response = client.get(UHD + "/download")
    assert "attachment" in response.headers["Content-Disposition"]
    assert len(response.data) == item["uhd"]["bytes"]
    assert [p.read_bytes() for p in pictures] == originals
    assert preview.read_bytes() == b"existing preview"
    assert client.post(UHD, headers=GENERATE).status_code == 202
    assert worker._queue.unfinished_tasks == 0


def test_uhd_refuses_gaps_and_symlinks(app, root):
    folder = mission(root, captured_frames=2)
    first = frame(folder, 1)
    third = frame(folder, 3)
    client = app.test_client()
    assert client.post(UHD, headers=GENERATE).status_code == 409
    third.unlink()
    first.with_name("frame_000002.jpg").symlink_to(first)
    assert client.post(UHD, headers=GENERATE).status_code == 409


@pytest.mark.skipif(not shutil.which("ffprobe") or not shutil.which("ffmpeg"), reason="Requires ffmpeg")
def test_completed_capture_automatically_creates_both_videos(app, root):
    client = app.test_client()
    started = client.post("/api/timelapse/start", json={"interval_seconds": 0.3, "frame_count": 2})
    assert started.status_code == 201
    item = wait_uhd(app, "completed")
    assert item["video"]["height"] == 1080
    assert item["uhd"]["height"] == 2160
    meta = json.loads((root / item["mission_id"] / "mission.json").read_text())
    assert meta["preview_video_encoding_completed_at"] <= meta["uhd_started_at"]
    assert meta["uhd_video"]["frames"] == item["frame_count"]


def test_uhd_defers_while_scheduled_and_checks_space(app, root, monkeypatch):
    from datetime import datetime, timedelta
    folder = mission(root, captured_frames=1)
    frame(folder, 1)
    client = app.test_client()
    runtime = app.extensions["cameraq_services"]
    scheduled = (datetime.now() + timedelta(hours=1)).isoformat()
    assert client.post("/api/timelapse/start", json={"scheduled_start_at": scheduled}).status_code == 201
    assert client.post(UHD, headers=GENERATE).status_code == 202
    worker = runtime.capture._preview_video
    assert worker._capture_holds and worker._process is None
    monkeypatch.setattr(runtime.storage, "status", lambda: {"supported": True, "free_bytes": 0, "warning_threshold_bytes": 1})
    client.post("/api/timelapse/stop")
    worker._queue.join()
    assert not worker._capture_holds
    assert "storage" in runtime.storage.mission(MISSION)["uhd_error"]


@pytest.mark.skipif(not shutil.which("ffprobe") or not shutil.which("ffmpeg"), reason="Requires ffmpeg")
def test_uhd_restart_replaces_interrupted_output_without_touching_originals(app, root):
    from cameraq.capture.preview_video import PreviewVideoService
    import logging
    folder = mission(root, captured_frames=1, uhd_state="processing")
    source = frame(folder, 1)
    before = source.read_bytes()
    partial = folder / "images/.viewing_4k.part"
    partial.write_bytes(b"interrupted")
    worker = PreviewVideoService(app.extensions["cameraq_services"].storage, logging.getLogger(),
                                 update_callback=lambda *_: None)
    try:
        assert wait_uhd(app, "completed")["uhd"]["frames"] == 1
        assert not partial.exists() and source.read_bytes() == before
        assert app.test_client().get(API + MISSION + "/preview").status_code == 404
    finally:
        worker.shutdown()
