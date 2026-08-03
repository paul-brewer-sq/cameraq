# Timelapse timing

cameraQ treats a time-bounded mission's wall-clock `stop_at` as authoritative.
Frame counts are planning estimates and never decide when capture completes.

## Boundaries

- An immediate mission records `actual_start_at` when it is accepted into the
  active capture state, before camera setup. Its `stop_at` is
  `actual_start_at + requested_duration_seconds`.
- A scheduled mission records `stop_at` when it is created:
  `scheduled_start_at + requested_duration_seconds`. Starting late does not move
  that boundary.
- Persisted timestamps are timezone-aware ISO 8601 wall-clock values. In-process
  code derives a monotonic deadline from the remaining wall-clock duration.
  Monotonic values are never persisted.
- On restart, cameraQ reads the original `stop_at`. An elapsed window is
  finalized without another frame; an open window gets a newly derived monotonic
  deadline.

For legacy active metadata without `stop_at`, cameraQ derives it from the
scheduled start when present, otherwise from `actual_start_at`/`started_at`, plus
`requested_duration_seconds`. If that duration is also legacy-only, the
configuration compatibility loader converts its original frame count and
interval into a duration. Completed legacy missions are not reinterpreted.

## Start-to-start cadence

The capture interval means nominal frame-start to frame-start spacing. Slots are
anchored to the mission start boundary, rather than calculated by sleeping after
each completed frame. If capture, writing, or camera recovery runs through one
or more slots, those slots are skipped and `skipped_capture_slots` is increased.
cameraQ never performs rapid catch-up captures and never moves `stop_at`.

Before every camera operation, cameraQ rechecks cancellation, mission state, the
wall-clock `stop_at`, and the derived monotonic deadline under the active-mission
lock. A manual exposure starts only if its requested exposure can finish by both
deadlines. An automatic exposure has no known duration, so it may start any time
strictly before `stop_at`. In either mode, a frame validly started before the
boundary is allowed to finish and be written afterward.

## Frame estimate

`estimated_frames` is for storage/video planning and display only. The estimate
uses a start-to-start planning cycle of:

`max(requested interval, requested manual exposure)`

and counts slots strictly inside the requested duration. Manual exposure is only
a known lower bound on the practical cycle. Automatic exposure duration, camera
overhead, recovery, image processing, and storage latency are not predictable at
planning time, so actual captures may be lower. Mission success never requires
`captured_frames == estimated_frames`.

## Completion

Capture finalization is persisted once using `capture_finalized_at` and a stable
machine-readable `completion_reason`. Preview queue intent is also persisted, so
concurrent stop checks and restart recovery cannot enqueue a second logical job.
The normal duration reason is `scheduled_duration_reached`; a scheduled mission
first handled after its window uses `scheduled_window_expired`.

A running user stop persists `stop_requested_at`, `user_stopped=true`, and
`completion_reason=user_stopped` before waking the capture loop. It never aborts a
camera or filesystem operation already in progress. No later frame begins, but a frame
that already began may finish and increment the actual count. One or more committed
frames follow the normal successful finalization and preview-video queue with
`completed_early=true`. A zero-frame stop is retained as `cancelled`, with
`preview_video_state=not_available` and a clear preview error. Scheduled pre-start
cancellation remains `user_cancelled` and does not enter capture finalization.
