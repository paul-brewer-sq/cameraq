# cameraQ Architecture

## 1. Architectural objective

cameraQ should be a small local appliance with clear separation between camera control, capture operations, system services, and the browser interface.

The architecture should remain simple enough to understand while preventing the web layer from becoming tightly coupled to Picamera2.

## 2. Technology stack

- Python 3
- Flask
- Picamera2
- Vanilla HTML
- Vanilla CSS
- Vanilla JavaScript
- JSON configuration
- Local filesystem storage
- Python standard logging
- FFmpeg runtime for lightweight timelapse preview generation

## 3. Proposed package structure

```text
cameraq/
├── pyproject.toml
├── run-cameraq.sh
├── src/
│   └── cameraq/
│       ├── __init__.py
│       ├── __main__.py
│       ├── app.py
│       ├── config.py
│       ├── cli/
│       │   ├── main.py
│       │   ├── registry.py
│       │   ├── status.py
│       │   ├── wifi.py
│       │   ├── service.py
│       │   ├── logs.py
│       │   └── git.py
│       ├── camera/
│       │   ├── __init__.py
│       │   ├── base.py
│       │   ├── picamera2_backend.py
│       │   ├── mock_backend.py
│       │   └── service.py
│       ├── capture/
│       │   ├── __init__.py
│       │   ├── still.py
│       │   ├── timelapse.py
│       │   └── jobs.py
│       ├── storage/
│       │   ├── __init__.py
│       │   ├── service.py
│       │   └── missions.py
│       ├── system/
│       │   ├── __init__.py
│       │   └── service.py
│       ├── logging_service.py
│       ├── api/
│       │   ├── __init__.py
│       │   ├── camera.py
│       │   ├── capture.py
│       │   ├── storage.py
│       │   ├── system.py
│       │   └── logs.py
│       ├── static/
│       │   ├── index.html
│       │   ├── styles.css
│       │   └── app.js
│       └── templates/
│           └── index.html
├── tests/
├── config/
│   └── cameraq.json
├── data/
│   └── missions/
└── logs/
```

Codex may adjust exact filenames, but the separation of responsibilities should remain.

## 4. Core services

### 4.1 Camera service

The Camera Service shall:

- Own the single camera backend instance
- Initialize and release the camera
- Apply configuration
- Report camera state
- Start and stop preview
- Capture still frames
- Apply per-time-lapse manual exposure and restore automatic exposure afterward
- Provide preview frames to the web layer
- Coordinate exclusive camera operations

No Flask route shall instantiate Picamera2 directly.

### 4.2 Camera backend interface

A small backend abstraction shall allow:

- Real Picamera2 operation
- Mock or simulation operation

Suggested interface capabilities:

- initialize
- shutdown
- get_status
- configure
- start_preview
- stop_preview
- get_preview_frame
- capture_still

The interface should remain narrow and practical.

### 4.3 Capture service

The Capture Service shall:

- Execute still capture
- Start and stop time-lapse jobs
- Maintain job status
- Prevent conflicting operations
- Record timestamps and frame counts
- Convert requested mission hours/minutes into seconds and calculate frame count
- Log capture events
- Write mission metadata
- Persist optional scheduled starts and start them from a backend scheduler
- Queue a 1080p preview encode after successful natural or user-stopped time-lapse frame capture

Long-running jobs shall not block Flask request threads.

A simple worker thread with proper locking and stop signaling is acceptable in v0.1.

Preview encoding uses a separate single-consumer daemon worker. It invokes ffmpeg with a
safe argument list and captures diagnostic output without emitting progress lines to the
browser log. At most one ffmpeg process runs. The encoder never owns the camera lock; a
new still or time-lapse suspends an active encode and resumes it after camera work so
capture remains the resource priority.

### 4.4 Storage service

The Storage Service shall:

- Determine capacity, used space, and free space
- Create mission folders
- Generate unique filenames
- Validate destination paths
- Provide low-space warnings
- Prevent accidental overwrite
- Report active storage path
- Restore persisted scheduled mission metadata at startup
- List, resolve, and delete original still JPEGs for the Capture Library
- List and safely resolve generated timelapse preview MP4s for inline playback/download
- Atomically update a specific historical mission after another mission becomes active

### 4.5 System service

The System Service shall report:

- Hostname
- Uptime
- CPU temperature
- CPU utilization
- Memory utilization
- Disk utilization
- Application version
- Raspberry Pi power and throttling state

Where Raspberry Pi-specific commands are unavailable, the service shall return a supported=false or unavailable status rather than fail the application.

### 4.6 Logging service

The Logging Service shall:

- Use Python logging
- Write persistent logs to disk
- Retain a bounded in-memory buffer for browser display
- Keep routine `INFO` events in the persistent and browser destinations
- Send only `WARNING` and more severe application records to the terminal
- Suppress routine Werkzeug access records while retaining Werkzeug errors
- Suppress routine Picamera2/libcamera diagnostics while retaining native errors
- Include timestamp, severity, source, and message
- Be safe for use from background threads
- Expose recent entries through the API

## 5. Concurrency and ownership

Only the Camera Service may directly operate the camera backend.

The service shall use locking to prevent conflicting operations.

Examples of conflicts:

- Starting a second preview
- Starting two time-lapse jobs
- Capturing a still while camera reconfiguration is incomplete
- Releasing the camera while a job is active

The implementation should prefer clear rejection with a useful error message over hidden behavior.

## 6. State model

Suggested camera state:

```text
unavailable
idle
previewing
capturing_still
timelapse_running
error
```

Suggested time-lapse job state:

```text
not_started
scheduled
running
stopping
generating_preview
completed
cancelled
failed
```

`not_started` is the API's idle value. Scheduled and running are mutually exclusive
capture states. `stopping` means no additional frame may start while an already-started
capture is allowed to commit. `generating_preview` means the final usable frame set is
safely stored and camera capture is no longer active. The British spelling `cancelled` is retained for API
compatibility.

State shall be returned through the API and rendered by the frontend.

## 7. Preview architecture

For v0.1, an MJPEG stream is acceptable because it is simple and broadly supported.

The preview implementation should:

- Run in the browser
- Avoid a Qt or desktop-preview dependency
- Stop producing frames when preview is stopped
- Recover cleanly from browser disconnect
- Avoid creating multiple camera objects

The preview frame rate may be intentionally limited to reduce CPU and network load.

## 8. Configuration

Configuration shall be loaded from JSON and validated.

A default configuration shall be supplied.

Runtime changes should be persisted when appropriate.

Invalid values shall not be silently accepted.

## 9. Mission data model

Each capture session shall have a mission directory and metadata file.

A capture session is exactly one still request or one time-lapse run. Capture actions
always allocate a new mission and never append media to a terminal mission. Each new
mission begins at `frame_000001.jpg`. Still missions transition from `running` to
`completed` or `failed`; time-lapse missions transition from `running` to `completed`,
`cancelled`, or `failed`.

Suggested mission metadata fields:

```json
{
  "mission_id": "2026-07-14_083012_tide-test",
  "created_at": "2026-07-14T08:30:12-04:00",
  "mission_type": "timelapse",
  "scheduled_start_at": null,
  "started_at": "2026-07-14T08:30:12-04:00",
  "actual_start_at": "2026-07-14T08:30:12-04:00",
  "stop_at": "2026-07-14T09:30:12-04:00",
  "stop_requested_at": null,
  "actual_completed_at": null,
  "ended_at": null,
  "cancelled_at": null,
  "status": "running",
  "requested_duration_seconds": 3600.0,
  "requested_duration_hours": 1,
  "requested_duration_minutes": 0,
  "capture_span_seconds": 3540.0,
  "actual_duration_seconds": null,
  "capture_interval_seconds": 60.0,
  "exposure_time_seconds": 0.0,
  "resolution": {"width": 4056, "height": 3040},
  "requested_frame_count": 60,
  "calculated_requested_frame_count": 60,
  "frame_count": 1,
  "camera": {},
  "image_settings": {},
  "orientation": {},
  "capture_settings": {},
  "frames_captured": 0,
  "final_mission_state": null,
  "completion_reason": null,
  "completed_early": false,
  "user_stopped": false,
  "frame_capture_completed": false,
  "frame_capture_completed_at": null,
  "preview_video_state": "awaiting_capture",
  "preview_video_filename": "preview_1080p.mp4",
  "preview_video_path": "images/preview_1080p.mp4",
  "preview_video_encoding_started_at": null,
  "preview_video_encoding_completed_at": null,
  "preview_video_error": null,
  "storage_path": "",
  "errors": []
}
```

## 10. Simulation mode

cameraQ shall support a mock camera backend.

Simulation mode should:

- Allow the web application to run without a camera
- Produce a placeholder preview frame
- Create dummy image files or simple generated images
- Exercise time-lapse scheduling without physical hardware
- Support API and frontend testing

Real camera mode shall remain the default on the Raspberry Pi.

## 11. Startup and shutdown

The application shall support:

```bash
python -m cameraq
```

A convenience script may also be provided:

```bash
./run-cameraq.sh
```

Shutdown shall:

- Stop active jobs
- Stop preview
- Release the camera
- Flush logs
- Exit cleanly

The operator executable is a separate entry point:

```bash
cameraq status
```

The shell launcher enters `cameraq.cli.main`; it does not enter or replace
`cameraq.__main__`. Consequently `python3 -m cameraq`, `run-cameraq.sh`, and the
systemd service continue to start the web application exactly as before.

The CLI uses a shared command registry to build argparse and the `cameraq cli`
operator reference. Command handlers are separated by responsibility. Wi-Fi handlers
perform no NetworkManager mutations themselves: they delegate dry-run, systemd-backed
transition, rollback, and persistence to the installed `cameraq-mode` implementation.

## 12. v0.1 implementation decisions

The implemented package keeps the documented service boundaries while using a smaller route layout:

```text
src/cameraq/
├── __main__.py
├── app.py
├── runtime.py
├── config.py
├── errors.py
├── logging_service.py
├── api/routes.py
├── camera/
│   ├── base.py
│   ├── service.py
│   ├── preview.py
│   ├── orientation.py
│   ├── picamera2_backend.py
│   └── mock_backend.py
├── capture/service.py
├── storage/service.py
├── system/service.py
├── templates/index.html
└── static/
    ├── app.js
    └── styles.css
```

`RuntimeServices` is the composition root and owns shutdown order. Flask routes remain thin and obtain the single service graph from the application extensions. The Flask development reloader is disabled, and multi-process WSGI execution is unsupported because it would create multiple camera owners.

Configuration and mission metadata are written to temporary files in their destination directories, flushed, and atomically replaced. The capture service writes camera output to a temporary media path and moves it into its final unique name only after a nonempty capture succeeds.

The real camera backend uses a full-resolution main stream and a lower-resolution MJPEG
preview stream where supported. Picamera2 and libcamera live in one spawned, dedicated
camera-owner process behind `IsolatedCameraBackend`; the Flask and mission-supervisor
process never invokes native camera code directly. Serialized IPC commands have hard
deadlines. A nonresponsive child is terminated and reaped, which provides a genuine
kill boundary that a Python thread cannot. Preview JPEGs cross a bounded latest-frame
queue into the existing `PreviewOutput` buffer. Browser disconnects do not instantiate
or release camera objects.

The validated PiSP/IMX477 pipeline handles 0-degree, 180-degree, horizontal-mirror, and vertical-mirror transforms in hardware. Transpose-based 90-degree and 270-degree modes use a YUV preview stream transformed with Pillow and an RGB main stream captured and saved once through Pillow. Status reports the final, transposed dimensions and the active capture strategy.

Time-lapse planning stores requested duration as seconds and exposes whole hours/minutes.
`estimated_frames` uses the greater of requested interval and manual exposure as a
known lower-bound practical start-to-start cycle. It is display/planning metadata only.
The capture worker terminates from the authoritative `stop_at`, never from that estimate.
Legacy frame-count settings are converted to `frame_count × interval` duration.

Time-lapse jobs use one daemon mission thread, stop/wake events, a monotonic stop
deadline derived from persisted wall-clock `stop_at`, an independent mission watchdog,
and atomic status snapshots. Each camera-operation deadline
includes the manual-exposure settle/capture budget and configurable margin. Expected
progress is based on absolute start-to-start slots. Slots missed during capture,
writing, or recovery are skipped rather than replayed. Immediate starts use the worker directly. Scheduled starts use
the same worker to wait against Raspberry Pi local system time before taking the lock and
transitioning to capture, preventing duplicate starts across browser clients. The
backend derives nonnegative remaining time from `stop_at` and reports absolute,
offset-aware scheduled/start/completion timestamps plus the current backend timestamp.
Browsers format those values, calibrate a one-second display countdown, and refresh at
zero without owning the schedule.

Exposure is the sole mutable running-mission capture parameter. The mission supervisor
stores it in its locked status and atomically mirrors it to `mission.json`. Immediately
before each frame, the capture loop snapshots that value and passes it into the camera
service. The camera service applies the control under the same serialized camera
operation lock used for capture, so an in-flight frame cannot be reconfigured and the
next frame uses the update. Interval, duration, scheduler target, frame allocation,
mission thread, and mission folder remain immutable.

Mission JSON is the persistence boundary. `StorageService` restores the latest active
mission on startup, and `CaptureService` recreates a waiting scheduler for a persisted
`scheduled` mission. If its `stop_at` already passed, it is finalized as
`scheduled_window_expired` without capture. An interrupted running/recovering mission
reads the original wall-clock `stop_at`; if time remains, cameraQ derives a new
process-local monotonic deadline and resumes at the first eligible absolute slot.
Monotonic timestamps are never persisted.

Schema version 8 retains legacy aliases and the version-7 requested/actual timing,
authoritative `stop_at`, estimated/actual/skipped counts, idempotent finalization
evidence, and stable completion reasons. It additively records `stop_requested_at`,
`user_stopped`, and `completed_early`; missing fields in older metadata remain valid. New Mission
creation is the backend-authoritative terminal-to-idle transition for the time-lapse UI.

Frontend actions are rendered from polled backend state. Scheduled and running states
use non-action status controls with separate cancel/stop actions; terminal states expose
New Mission. Mission tones are shared by the header, Mission card, Capture Settings card,
and primary status area. Shared CSS variables provide muted red normal/destructive
actions while bright red remains reserved for failures.

Manual exposure is a normal `TimelapseConfig` field. At mission start `CameraService`
asks the backend to disable AE and set `ExposureTime` and `FrameDurationLimits`; zero
keeps AE enabled. Mission completion, cancellation, failure, and shutdown restore AE.
The mock backend records the same setting without introducing real capture delays.

Saved captures share `image.jpeg_quality`. The shipped value is `100`; Picamera2 receives
it through its quality option, while Pillow receives it in software-orientation and mock
save calls. Lower preview-stream quality remains independent of capture quality.

The Media Library is a read/list/delete view over existing mission folders, not a second
media store. It generates still thumbnails in memory, streams original JPEGs, exposes
only metadata-declared completed preview MP4s, and validates mission and filename path
components before access. Deletion updates the original still mission's frame counters
atomically. Individual time-lapse frames remain excluded.

After the final requested JPEG commits, the mission moves from `running` to
`generating_preview` and the capture worker releases camera resources. The preview worker
runs fixed 30 fps H.264/yuv420p 1920 × 1080 scaling/padding and writes
`images/preview_1080p.mp4`; originals are untouched. Success moves the mission to
`completed`. Failure also ends at `completed` because capture succeeded, while
`preview_video_state=failed` and `preview_video_error` preserve the post-processing
failure. A camera-recovery failure remains mission `failed`; if valid frames exist, the
same encoder creates a partial artifact without changing that terminal state. Startup
requeues interrupted partial previews, accepts an already valid fast-start MP4, and
continues to record interrupted normal completed-mission encodes as preview failures.

A running user Stop sets the mission to `stopping`, persists the request, and wakes the
mission loop without invoking the camera abort boundary. The loop therefore finishes an
in-flight exposure/write but starts no new frame. With at least one committed JPEG, the
same idempotent successful finalizer used by the scheduled end records the actual end
and count, sets `completed_early=true`, and queues the same encoder exactly once. With no
usable JPEG, the mission closes as `cancelled` and no encoder is queued. A Stop received
after finalization begins is an idempotent no-op.

Hard camera-worker termination is reserved for two explicit ownership boundaries: a
camera operation that has exceeded its reliability deadline, and application shutdown.
Stopping one time-lapse, cancelling a scheduled mission, and stopping preview never use
that boundary. If the isolated worker exits unexpectedly, the operation that observed
the lost IPC connection fails with the original worker-exit cause, the dead process and
connection are reaped, and the next explicit preview, still, or time-lapse operation
makes one serialized restart attempt. Recovery does not turn the failed operation into a
success or retry indefinitely.

Mission storage maintains one process-local current mission pointer, but capture actions
never reuse it. Terminal mission folders are historical records, and the storage layer
rejects any attempt to allocate another frame in a completed, cancelled, or failed
mission.
