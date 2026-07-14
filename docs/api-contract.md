# cameraQ v0.1 API Contract

## 1. Purpose

This document defines the initial REST API between the vanilla JavaScript frontend and the Python backend.

Exact endpoint names may be adjusted during implementation, but behavior and responsibilities should remain consistent.

All responses shall use JSON unless returning preview image data.

## 2. Common response pattern

Successful response:

```json
{
  "ok": true,
  "data": {}
}
```

Error response:

```json
{
  "ok": false,
  "error": {
    "code": "camera_unavailable",
    "message": "No supported camera is available."
  }
}
```

## 3. Application

### GET `/api/status`

Returns a combined application summary.

Suggested fields:

```json
{
  "ok": true,
  "data": {
    "version": "0.1.0",
    "camera_state": "idle",
    "preview_active": false,
    "timelapse": {
      "state": "not_started"
    },
    "warnings": []
  }
}
```

## 4. Camera

### GET `/api/camera/status`

Returns:

- Camera availability
- Camera model
- Camera state
- Resolution
- Preview state
- Current settings

### POST `/api/camera/preview/start`

Starts browser preview.

### POST `/api/camera/preview/stop`

Stops browser preview.

### GET `/api/camera/preview/stream`

Returns the preview stream.

MJPEG is acceptable for v0.1.

### POST `/api/camera/capture`

Captures one still image.

Suggested request:

```json
{
  "mission_name": "test-capture"
}
```

Suggested response:

```json
{
  "ok": true,
  "data": {
    "path": "data/missions/2026-07-14_083012_test-capture/images/frame_000001.jpg",
    "captured_at": "2026-07-14T08:30:12-04:00"
  }
}
```

## 5. Configuration

### GET `/api/config`

Returns current persisted configuration.

### PUT `/api/config/image`

Updates:

- width
- height
- format
- jpeg_quality

### PUT `/api/config/orientation`

Updates:

- rotation
- horizontal_mirror
- vertical_mirror

### PUT `/api/config/timelapse`

Updates:

- interval_seconds
- frame_count

All configuration input shall be validated by the backend.

## 6. Time-lapse

### POST `/api/timelapse/start`

Suggested request:

```json
{
  "mission_name": "tide-test",
  "interval_seconds": 60,
  "frame_count": 360
}
```

### POST `/api/timelapse/stop`

Requests a clean stop.

### GET `/api/timelapse/status`

Suggested response:

```json
{
  "ok": true,
  "data": {
    "state": "running",
    "mission_id": "2026-07-14_083012_tide-test",
    "frames_captured": 18,
    "total_frames": 360,
    "interval_seconds": 60,
    "started_at": "2026-07-14T08:30:12-04:00",
    "last_frame_at": "2026-07-14T08:47:12-04:00",
    "destination": "data/missions/2026-07-14_083012_tide-test"
  }
}
```

## 7. Storage

### GET `/api/storage/status`

Returns:

- path
- total_bytes
- used_bytes
- free_bytes
- percent_used
- warning
- warning_threshold_bytes

## 8. System

### GET `/api/system/status`

Returns:

- hostname
- uptime_seconds
- cpu_temperature_c
- cpu_percent
- memory_percent
- disk_percent
- application_version
- power_status
- throttling_status
- supported flags for platform-specific fields

Suggested power status:

```json
{
  "supported": true,
  "raw": "0x0",
  "undervoltage_now": false,
  "undervoltage_occurred": false,
  "throttled_now": false,
  "throttled_occurred": false
}
```

## 9. Logs

### GET `/api/logs?limit=200`

Returns recent log entries.

Suggested entry:

```json
{
  "timestamp": "2026-07-14T08:30:12-04:00",
  "level": "INFO",
  "source": "camera_service",
  "message": "Preview started."
}
```

### POST `/api/logs/clear-view`

Clears the browser-visible in-memory log buffer only.

It shall not delete persistent log files unless a separate explicit function is added later.

## 10. HTTP behavior

Use standard HTTP status codes:

- 200 success
- 201 resource or job created
- 400 invalid input
- 404 unavailable resource
- 409 state conflict
- 500 internal failure
- 503 camera or service unavailable

State conflicts should return useful messages.

Example:

```json
{
  "ok": false,
  "error": {
    "code": "timelapse_already_running",
    "message": "A time-lapse job is already active."
  }
}
```
