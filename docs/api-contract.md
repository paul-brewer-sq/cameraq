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

If frame capture succeeded but preview generation did not, `timelapse.state` remains
`completed`, its `preview_video_state` is `failed`, and `warnings` includes
`preview_generation_failed`.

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
  "mission_name": "test-capture",
  "exposure_time_seconds": 8
}
```

Suggested response:

```json
{
  "ok": true,
  "data": {
    "mission_id": "2026-07-14_083012_test-capture",
    "mission_path": "data/missions/2026-07-14_083012_test-capture",
    "path": "data/missions/2026-07-14_083012_test-capture/images/frame_000001.jpg",
    "captured_at": "2026-07-14T08:30:12-04:00",
    "frame_number": 1,
    "exposure_time_seconds": 8.0
  }
}
```

Every request creates a new `still` mission. The saved image is always
`frame_000001.jpg`; an existing active or terminal mission is never reused.
`exposure_time_seconds` is optional and must be from 0 through 86400. Zero uses the
existing automatic-exposure behavior. A positive value temporarily applies manual
exposure for this still and restores automatic exposure afterward. When omitted, the
saved Capture Settings exposure is used.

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
- duration_hours
- duration_minutes
- exposure_time_seconds (`0` means automatic exposure)
- output_frame_rate (planning estimate only; defaults to 10 fps)

`duration_hours` must be a whole number zero or greater, `duration_minutes` must be a
whole number from 0 through 59, and their total must be greater than zero.
`interval_seconds` must be greater than zero, and `exposure_time_seconds` must be zero or
greater. The settings may be saved when Exposure Time is longer than Capture Interval because
the shared exposure remains valid for still capture. The response includes read-only `duration_seconds`,
`calculated_frame_count`, and the compatibility alias `frame_count`.

Schema-v2 callers may still send `frame_count`; the backend translates it to
`frame_count × interval_seconds` of requested duration. New clients shall send duration.

All configuration input shall be validated by the backend.

## 6. Time-lapse

### POST `/api/timelapse/start`

Suggested request:

```json
{
  "mission_name": "tide-test",
  "interval_seconds": 60,
  "duration_hours": 6,
  "duration_minutes": 0,
  "exposure_time_seconds": 8,
  "scheduled_start_at": "2026-07-21T20:30:00"
}
```

Starting or scheduling a time-lapse additionally requires Capture Interval to be greater than or
equal to Exposure Time. A violation returns `Timelapse Capture Interval must be greater than or
equal to Exposure Time.` Saving settings and one-off still capture do not apply this relationship.

The backend calculates frames as
`max(1, floor(requested_duration_seconds / interval_seconds))`. The first frame is
scheduled at elapsed time zero, so the final frame does not fall after the requested
window. A 40-minute duration and 20-second interval calculates 120 frames. The output
planning frame rate defaults to 10 fps and is returned for rendered-duration estimates;
the automatic review MP4 uses a separate fixed 30 fps encoder setting.

`scheduled_start_at` is optional. An empty or omitted value begins immediately. A naive
ISO local date/time is interpreted using the Raspberry Pi system timezone and must be in
the future. An offset-aware ISO timestamp is also accepted and normalized to local time.
Invalid past values return `scheduled_start_not_future` with HTTP 400.

Every successful start allocates a new `timelapse` mission and returns its new
`mission_id` and `destination`. Frame numbering starts at `frame_000001.jpg` for each
run. Completed, cancelled, and failed missions are never reopened for later runs.

## 6.1 Missions

### GET `/api/missions/active`

Returns the process-local active mission metadata, or `null` when no mission is active.

### POST `/api/missions`

Creates a timestamped manual mission folder and makes it active. Creating another
mission supersedes an unfinished manual mission, which is retained with
`status=cancelled`.

Suggested request:

```json
{
  "name": "tide-test"
}
```

Mission names are sanitized for use in a folder identifier while the original display name is retained in `mission.json`.

Still capture and time-lapse start always create a new timestamped mission, regardless
of the current active mission. Supplying `mission_name` names that new operation-owned
mission; otherwise `still-capture` or `timelapse` is used.

### POST `/api/timelapse/stop`

Requests a clean stop for a running mission or cancels a scheduled mission before it
starts.

### Terminal state and New Mission

After `completed`, `cancelled`, or `failed`, creating a manual mission with
`POST /api/missions` transitions the process-local time-lapse status back to
`not_started`. This makes the `New Mission` UI action backend-authoritative and visible
consistently after refresh or from another client.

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
    "exposure_time_seconds": 8,
    "requested_duration_seconds": 21600,
    "requested_duration_hours": 6,
    "requested_duration_minutes": 0,
    "capture_span_seconds": 21540,
    "output_frame_rate": 10,
    "estimated_video_duration_seconds": 36,
    "scheduled_start_at": "2026-07-21T20:30:00-04:00",
    "started_at": "2026-07-14T08:30:12-04:00",
    "last_frame_at": "2026-07-14T08:47:12-04:00",
    "remaining_seconds": 20520.0,
    "estimated_completion_at": "2026-07-14T14:29:12-04:00",
    "destination": "data/missions/2026-07-14_083012_tide-test",
    "frame_capture_completed": false,
    "preview_video_state": "awaiting_capture",
    "preview_video_filename": "preview_1080p.mp4",
    "preview_video_path": "images/preview_1080p.mp4",
    "preview_video_error": null,
    "scheduled_timezone": "EDT",
    "scheduled_utc_offset": "-04:00",
    "local_timezone": "EDT",
    "local_utc_offset": "-04:00",
    "local_time": "2026-07-21T20:25:00-04:00",
    "server_time": "2026-07-21T20:25:00-04:00"
  }
}
```

`remaining_seconds` and `estimated_completion_at` are backend-owned timing values.
While a job is `running` or `stopping`, remaining time is clamped to zero and the
completion estimate is an offset-aware ISO 8601 timestamp for the final scheduled frame.
A `generating_preview` or `completed` job reports zero remaining seconds. `cancelled`, `failed`, and
`not_started` jobs report `null` timing values, and terminal jobs do not retain an ETA.

The time-lapse state values are `not_started` (idle), `scheduled`, `running`,
`stopping`, `generating_preview`, `completed`, `cancelled`, and `failed`.
`generating_preview` means frame capture succeeded and the camera has been released
while the 1080p MP4 is processed. The legacy `not_started` and British
spelling `cancelled` remain in the v0.1 API for compatibility. Scheduled status includes
`starts_in_seconds`; all browsers must render from this backend status rather than
starting their own timers.

Scheduled status includes a nonnegative `starts_in_seconds`, scheduled timezone data,
and `server_time`. A browser may calibrate a once-per-second display countdown from the
scheduled and server timestamps. At zero it refreshes status and displays `Starting…`
until the backend reports `running`; it must never start the mission itself.

Scheduled missions are persisted in `mission.json`. On application startup, a scheduled
mission is restored and its single scheduler resumes. A persisted `running` mission
cannot be resumed and is marked `failed` because camera and monotonic timing state cannot
be reconstructed safely.

## 6.2 Mission metadata schema

Every new still and time-lapse mission writes schema version 4 metadata. Core fields are:

```json
{
  "schema_version": 4,
  "mission_id": "2026-07-21_195500_tide-test",
  "name": "tide-test",
  "mission_type": "timelapse",
  "status": "scheduled",
  "created_at": "2026-07-21T19:55:00-04:00",
  "scheduled_start_at": "2026-07-21T20:30:00-04:00",
  "started_at": null,
  "ended_at": null,
  "cancelled_at": null,
  "requested_duration_seconds": 21600.0,
  "requested_duration_hours": 6,
  "requested_duration_minutes": 0,
  "capture_span_seconds": 21540.0,
  "actual_duration_seconds": null,
  "capture_interval_seconds": 60.0,
  "exposure_time_seconds": 8.0,
  "resolution": {"width": 4056, "height": 3040},
  "requested_frame_count": 360,
  "calculated_requested_frame_count": 360,
  "frame_count": 0,
  "frames_captured": 0,
  "output_frame_rate": 10,
  "estimated_video_duration_seconds": 36.0,
  "final_mission_state": null,
  "frame_capture_completed": false,
  "frame_capture_completed_at": null,
  "preview_video_state": "awaiting_capture",
  "preview_video_filename": "preview_1080p.mp4",
  "preview_video_path": "images/preview_1080p.mp4",
  "preview_video_encoding_started_at": null,
  "preview_video_encoding_completed_at": null,
  "preview_video_error": null
}
```

Existing nested `camera`, `image_settings`, `orientation`, and `capture_settings` objects,
plus `storage_path`, `errors`, and update timestamps, remain available. Non-applicable
fields are explicit `null` values. `requested_frame_count` is now the calculated request,
while `frame_count` and `frames_captured` remain actual-count aliases. `status` remains
the current/final state and `final_mission_state` is populated only for `completed`,
`cancelled`, or `failed`. Existing schema-v2 readers can continue using the retained
field names; old scheduled metadata containing only `frame_count` is restored with its
original frame count. A preview failure leaves `status=completed`,
`final_mission_state=completed`, and `frame_capture_completed=true`; the separate preview
state/error records that post-processing failed while the captured JPEG sequence remains
valid.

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

## 7.1 Media Library

### GET `/api/captures`

Lists completed still-capture JPEGs in reverse chronological order. Each item includes
`mission_id`, `filename`, `media_type=still`, `captured_at`,
`exposure_time_seconds`, `resolution`, and
`size_bytes`. Mission IDs and filenames remain API identifiers even though the browser card does
not display filenames.

### GET `/api/media`

Lists Library items in reverse chronological order. Still entries retain the fields from
`/api/captures`; completed preview entries add `media_type=video`, a display `title`,
creation timestamp, 1920 × 1080 resolution, and file size. Individual time-lapse JPEG
frames are not listed.

### GET `/api/captures/<mission_id>/<filename>/thumbnail`

Returns a generated display thumbnail. It is not stored as capture media.

### GET `/api/captures/<mission_id>/<filename>/download`

Downloads the unmodified original JPEG as an attachment.

### DELETE `/api/captures/<mission_id>/<filename>`

Deletes the original still JPEG and updates its mission metadata. Browser UI must obtain
explicit confirmation before calling this endpoint. Time-lapse media is not exposed by
these Capture Library endpoints.

### GET `/api/videos/<mission_id>/<filename>`

Returns a metadata-declared completed MP4 inline with conditional/range request support
for the HTML5 player.

### GET `/api/videos/<mission_id>/<filename>/download`

Downloads the same MP4 as an attachment. Both routes accept only a direct mission
identifier and the fixed `preview_1080p.mp4` filename, verify mission metadata and file
state, and reject traversal or arbitrary filesystem paths.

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

Mission lifecycle entries use Raspberry Pi local date/time with seconds and timezone,
including `Time-lapse scheduled for …`, `Scheduled time-lapse started at …`,
`Scheduled time-lapse canceled before start.`, running stop, completion, and failure.
Polling endpoints do not emit user-facing log entries.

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
