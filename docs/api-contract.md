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

Returns a combined application summary. The `camera`, `storage` and `timelapse` objects include the snapshots used by Control. The individual endpoints remain available.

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

### POST `/api/timelapse/plan`

Send positive `duration_seconds` and a start choice. This read-only calculation returns
`start_at`, `stop_at`, `start_label` and `finish_label` in Pi local time.

| start_mode | Additional fields |
|---|---|
| `now` | None |
| `delay` | `delay_hours` (0–9999), `delay_minutes` (0–59), whole numbers totaling at least one minute |
| `time_of_day` | `time_of_day` in 24-hour `HH:MM` format |

Use the same choice in `PUT /api/config/timelapse`. Set stores intent only. On Begin,
POST the saved timelapse object as `committed` to the start endpoint. The Pi checks it
against the current configuration and resolves a new window at acceptance. A skipped
local minute returns HTTP 400 with `nonexistent_local_time`. A repeated minute uses
the earliest still-future instant. Restoration uses the original absolute boundaries.

### POST `/api/timelapse/start`

Suggested request:

```json
{
  "mission_name": "tide-test",
  "interval_seconds": 60,
  "duration_hours": 6,
  "duration_minutes": 0,
  "exposure_time_seconds": 8,
  "start_mode": "time_of_day",
  "time_of_day": "20:30"
}
```

Starting or scheduling a time-lapse additionally requires Capture Interval to be greater than or
equal to Exposure Time. A violation returns `Timelapse Capture Interval must be greater than or
equal to Exposure Time.` Saving settings and one-off still capture do not apply this relationship.

The backend reports `estimated_frames` for planning only. It uses
`max(interval_seconds, exposure_time_seconds)` as the known lower-bound practical
start-to-start cycle; automatic exposure and camera/storage overhead remain unknown.
The estimate never controls mission completion. A 40-minute duration and 20-second
interval estimates 120 frames. The output planning frame rate defaults to 10 fps and is
returned for rendered-duration estimates; the automatic review MP4 uses a separate
fixed 30 fps encoder setting.

Older direct requests may supply `scheduled_start_at` in place of a start choice. Direct capture parameters without either choice begin immediately. A naive
ISO local date/time is interpreted using the Raspberry Pi system timezone and must be in
the future. An offset-aware ISO timestamp is also accepted and normalized to local time.
Invalid past values return `scheduled_start_not_future` with HTTP 400.
The persisted `stop_at` is `scheduled_start_at + requested duration`; a late start never
moves it. Immediate capture records `actual_start_at` before camera setup and calculates
`stop_at` from that acceptance boundary.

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
starts. A running stop is idempotent: the first request persists `stop_requested_at`,
sets state `stopping`, prevents another frame from starting, and lets an in-progress
capture finish. If at least one usable frame exists, the mission continues through
`generating_preview` and completes with `completion_reason=user_stopped` and
`completed_early=true`. With zero usable frames it ends `cancelled`, reports preview
state `not_available`, and does not queue ffmpeg. Calls while already stopping,
finalizing, terminal, or idle return current status without starting another job.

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
    "captured_frames": 18,
    "total_frames": 360,
    "estimated_frames": 360,
    "skipped_capture_slots": 0,
    "interval_seconds": 60,
    "exposure_time_seconds": 8,
    "requested_duration_seconds": 21600,
    "requested_duration_hours": 6,
    "requested_duration_minutes": 0,
    "capture_span_seconds": 21540,
    "output_frame_rate": 10,
    "estimated_video_duration_seconds": 36,
    "scheduled_start_at": "2026-07-21T20:30:00-04:00",
    "started_at": "2026-07-21T20:30:12-04:00",
    "actual_start_at": "2026-07-21T20:30:12-04:00",
    "stop_at": "2026-07-22T02:30:00-04:00",
    "actual_completed_at": null,
    "completion_reason": null,
    "completed_early": false,
    "user_stopped": false,
    "stop_requested_at": null,
    "last_frame_at": "2026-07-14T08:47:12-04:00",
    "remaining_seconds": 20520.0,
    "estimated_completion_at": "2026-07-22T02:30:00-04:00",
    "progress_percent": 4.8,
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
While a job is capturing, remaining time is wall-clock `stop_at - now`, clamped to zero,
and ETA equals `stop_at`. Progress is elapsed time inside the authoritative window, not
frame-count percentage. Terminal states report zero remaining seconds and retain
`stop_at` for display/audit while no longer reporting an active ETA. `stopping` also
reports zero remaining mission time and no ETA because no new frame will start.

The time-lapse state values are `not_started` (idle), `scheduled`, `running`,
`recovering_camera`, `stopping`, `generating_preview`, `completed`, `cancelled`, and `failed`.
`stopping` means an already-started capture may still be finishing. `generating_preview`
means frame capture succeeded, normally or early, and the camera has been released
while the 1080p MP4 is processed. The legacy `not_started` and British
spelling `cancelled` remain in the v0.1 API for compatibility. Scheduled status includes
`starts_in_seconds`; all browsers must render from this backend status rather than
starting their own timers.

Scheduled status includes a nonnegative `starts_in_seconds`, scheduled timezone data,
and `server_time`. A browser may calibrate a once-per-second display countdown from the
scheduled and server timestamps. At zero it refreshes status and displays `Starting…`
until the backend reports `running`; it must never start the mission itself.

### GET `/api/timelapse/exposure`

Returns the mutable exposure of the running mission:

```json
{
  "ok": true,
  "data": {
    "mode": "manual",
    "exposure_time_seconds": 10.0,
    "mission_id": "2026-07-26_194500_sunset",
    "mission_name": "Sunset_2026-07-26"
  }
}
```

### PUT `/api/timelapse/exposure`

Accepts `{"exposure_time_seconds": 0}` for automatic exposure or a positive number of
seconds for manual exposure. The current camera operation is not interrupted. The
capture loop snapshots and applies the updated value immediately before the next frame.
The endpoint does not change interval, frame count, mission thread, mission ID, or
storage destination.

Only `running` and `recovering_camera` are live-exposure mission states. Other states
return `409 no_active_mission`. Invalid values return `400 invalid_exposure`.

Scheduled and running missions are persisted in `mission.json`. Startup reads the
wall-clock `stop_at`; an expired mission is finalized without another frame, while an
open running mission receives a newly derived in-process monotonic deadline. Persisted
monotonic values are never used. Successfully committed frames remain available.

## 6.2 Mission metadata schema

Every new still and time-lapse mission writes schema version 8 metadata. Core fields are:

```json
{
  "schema_version": 8,
  "mission_id": "2026-07-21_195500_tide-test",
  "name": "tide-test",
  "mission_type": "timelapse",
  "status": "scheduled",
  "created_at": "2026-07-21T19:55:00-04:00",
  "scheduled_start_at": "2026-07-21T20:30:00-04:00",
  "started_at": null,
  "actual_start_at": null,
  "stop_at": "2026-07-22T02:30:00-04:00",
  "actual_completed_at": null,
  "ended_at": null,
  "cancelled_at": null,
  "stop_requested_at": null,
  "requested_duration_seconds": 21600.0,
  "requested_duration_hours": 6,
  "requested_duration_minutes": 0,
  "capture_span_seconds": 21540.0,
  "actual_duration_seconds": null,
  "capture_interval_seconds": 60.0,
  "exposure_time_seconds": 8.0,
  "exposure_changes": [],
  "resolution": {"width": 4056, "height": 3040},
  "requested_frame_count": 360,
  "calculated_requested_frame_count": 360,
  "estimated_frames": 360,
  "frame_count": 0,
  "frames_captured": 0,
  "captured_frames": 0,
  "skipped_capture_slots": 0,
  "output_frame_rate": 10,
  "estimated_video_duration_seconds": 36.0,
  "final_mission_state": null,
  "terminal_mission_state": null,
  "completion_reason": null,
  "completed_early": false,
  "user_stopped": false,
  "capture_finalized_at": null,
  "frame_capture_completed": false,
  "frame_capture_completed_at": null,
  "capture_ended_at": null,
  "failure_at": null,
  "completed_frame_count": 0,
  "expected_frame_estimate": 360,
  "capture_failures": [],
  "consecutive_capture_failures": 0,
  "recovery_attempt_count": 0,
  "recovery_started_at": null,
  "recovery_completed_at": null,
  "recovery_attempt_details": [],
  "last_successful_frame_at": null,
  "last_successful_frame_number": null,
  "failure_code": null,
  "failure_message": null,
  "partial_preview": false,
  "watchdog_triggered_at": null,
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
while `frame_count`, `frames_captured`, and `captured_frames` remain actual-count aliases.
`estimated_frames` is never a completion target. `status` remains
the current/final state and `final_mission_state` is populated only for `completed`,
`cancelled`, or `failed`. Existing schema-v2 readers can continue using the retained
field names; old scheduled metadata containing only `frame_count` is restored with its
original frame count. A preview failure leaves `status=completed`,
`final_mission_state=completed`, and `frame_capture_completed=true`; the separate preview
state/error records that post-processing failed while the captured JPEG sequence remains
valid.

For a user-stopped run with usable frames, `status` progresses through `stopping` and
`generating_preview` to `completed`; `user_stopped=true`, `completed_early=true`, actual
timing/count fields reflect the committed frame set, and preview status/error fields
retain their normal meanings. A zero-frame user stop has `status=cancelled`,
`user_stopped=true`, `completed_early=false`, and
`preview_video_state=not_available`. These schema-8 fields are optional to readers;
older metadata without them remains valid and is interpreted as not user-stopped.

`capture_failures` and `recovery_attempt_details` are append-only bounded histories.
A responsive worker that cannot settle the shutter records `failure_kind=exposure_control`,
`failure_code=exposure_not_applied` and the skipped slot. After the configured retry
budget, `exposure_control_exhausted` ends the mission. A frame write failure uses
`storage_write_failed`. Neither condition requests camera reinitialization.
Transient camera recovery uses `status=recovering_camera` and success returns it to `running`.
Exhausted recovery uses `status=failed`, `failure_code=camera_recovery_exhausted`, and
keeps `frame_capture_completed=false`. If committed frames exist,
`partial_preview=true` and `preview_video_state` progresses from `queued` through
`processing` to `completed` without changing the failed terminal mission state.

`exposure_changes` is an append-only history of effective live updates. Each entry
contains an offset-aware ISO 8601 `time`, `old` and `new` values (`auto` or numeric
seconds), and the canonical CLI `command`. `exposure_time_seconds` and
`capture_settings.exposure_time_seconds` always contain the latest mission value.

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

### GET `/api/library` and mission downloads

The Pi generates only the automatic 1080p preview. The camera returns to
`idle` and the completed mission retains its `completed` result. Use
`GET /api/library/missions/<id>/preview` for playback and append `/download`
for the attachment.

The catalog field `uhd` describes a verified existing viewing copy or is null.
`GET /api/library/missions/<id>/4k/download` supports HTTP ranges and returns
404 when no verified file exists. The former generation POST is removed.
Legacy job fields in archived mission metadata are ignored.

### GET `/api/media`

Lists Library items in reverse chronological order. Still entries retain the fields from
`/api/captures`; completed preview entries add `media_type=video`, a display `title`,
creation timestamp, 1920 × 1080 resolution, and file size. Failed-mission preview
entries use `title=Partial Timelapse Preview`, `partial_preview=true`, and
`mission_state=failed`; successfully finalized user-stopped videos include
`completed_early=true`, `completion_reason=user_stopped`, and a stopped-early title.
The same safe inline and download routes apply. Individual
time-lapse JPEG frames are not listed.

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

Returns recent application entries, including an opaque ID for each record. The browser uses the last 200 entries.
Without a cursor, data is an array. Supply `after=<last ID>` for an object with
`entries` and `reset`. Append only new entries when `reset` is false. If the ID
has expired or the service has restarted, `reset` is true and entries replace
the local buffer. Both forms use the in-memory log, even after Clear View.

Suggested entry:

```json
{
  "timestamp": "2026-07-14T08:30:12-04:00",
  "level": "INFO",
  "source": "camera_service",
  "message": "Preview started."
}
```

### GET `/api/logs/full` and `/api/logs/download`

Both serve UTF-8 text from the retained application files in chronological order.
The first opens inline and the second downloads a timestamped attachment. Neither
accepts file paths. Browser exports redact sensitive lines and local path prefixes.
The recent panel clears its display locally in the current tab.

### POST `/api/logs/clear-view`

Clears the browser-visible in-memory log buffer only.

Persistent files are never cleared by this endpoint.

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
