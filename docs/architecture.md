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
- Optional FFmpeg in later releases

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
- Log capture events
- Write mission metadata

Long-running jobs shall not block Flask request threads.

A simple worker thread with proper locking and stop signaling is acceptable in v0.1.

### 4.4 Storage service

The Storage Service shall:

- Determine capacity, used space, and free space
- Create mission folders
- Generate unique filenames
- Validate destination paths
- Provide low-space warnings
- Prevent accidental overwrite
- Report active storage path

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
running
stopping
completed
cancelled
failed
```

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

Suggested mission metadata fields:

```json
{
  "mission_id": "2026-07-14_083012_tide-test",
  "created_at": "2026-07-14T08:30:12-04:00",
  "status": "running",
  "camera": {},
  "image_settings": {},
  "orientation": {},
  "capture_settings": {},
  "frames_captured": 0,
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
