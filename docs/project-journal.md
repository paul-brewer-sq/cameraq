# Project Journal

## 2026-08-03

### Graceful user-stop finalization

- Changed a running Stop from cancellation/forced camera abort to an interruptible
  early-success path that finishes any in-flight capture and queues the existing MP4
  finalizer exactly once.
- Advanced mission metadata additively to schema version 8 with `stop_requested_at`,
  `user_stopped`, and `completed_early`; older files remain valid when those fields are
  absent.
- Added stopped-early status and Library presentation, explicit zero-frame handling,
  and focused capture/API/UI/encoder failure coverage.

### Decisions

- Scheduled pre-start cancellation remains distinct from stopping a running mission.
- A running stop with no usable frame is retained as `cancelled`; one or more usable
  frames is a successful early completion and uses the normal preview pipeline.
- Application shutdown retains its separate abort/cleanup behavior and is not treated
  as a user-stopped mission.

## 2026-07-14

### Milestones

- CameraQ GitHub repository created.
- Pi Connect selected over VNC.
- Codex CLI installed.
- GPT-5.6 Sol onboarding completed.
- Initial architecture reviewed and approved.

### Decisions

- Flask backend.
- Vanilla JavaScript frontend.
- Picamera2.
- One CameraService owning one Picamera2 instance.
- Browser MJPEG preview.
- Mission-oriented storage.
- Mock backend.
- Debian packages preferred over pip for hardware libraries.

### Open Questions

- Battery performance under Pi 5 load.
- Dual-stream vs. mode switching.
- Final preview frame rate.

## 2026-07-20

### Usability sprint

- Added time-lapse exposure as a normal mission parameter with interval validation and automatic-exposure restoration.
- Selected JPEG quality 100 for shipped still and time-lapse capture settings; JPEG remains the only saved format.
- Added backend-authoritative scheduled starts, persisted scheduled mission recovery, cancellation, and duplicate-start prevention.
- Expanded mission metadata to schema version 2 with scheduling, duration, exposure, resolution, frame-count, and cancellation fields.
- Added a Vanilla JavaScript Capture Library for thumbnail listing, original download, and confirmed deletion of still JPEGs.
- Added the fixed focal-length star-trail recommendation using a temporary crop-factor 500-rule approximation.

### Decisions

- Scheduled missions survive application restart through existing atomic `mission.json` files; no database or second scheduler subsystem was introduced.
- Already-running missions are not resumed after process loss because camera pipeline and monotonic timing state cannot be reconstructed safely.
- The Capture Library covers dedicated still missions only; time-lapse frames remain in mission folders.

## 2026-07-20

### Time-lapse state-visibility refinement

- Replaced the editable frame count with Mission Duration hours/minutes and backend
  `floor(duration / interval)` planning while retaining legacy frame-count compatibility.
- Added live frame/mission/video estimates, a server-clock-calibrated scheduled countdown,
  separate scheduled cancel and running stop actions, terminal New Mission behavior, and
  a header mission badge.
- Standardized neutral, amber, blue, green, muted-red action, and bright-red fault
  semantics across the header, cards, and primary action area.
- Added consistently formatted scheduled/start/cancel/stop/completion/failure logs.
- Advanced mission metadata to additive schema version 3 with requested duration
  components, calculated requested count, output planning rate, and final mission state.

### Decisions

- Capture cadence still takes the first frame at elapsed time zero. Requested Mission
  Duration is the planning window; capture span to the final frame is tracked separately.
- The 10 fps video-duration estimate is planning information only. cameraQ v0.1 does not
  render video.
- The browser displays the countdown but never owns or triggers the backend schedule.

## 2026-07-25

### 1080p timelapse preview sprint

- Added automatic fixed 30 fps 1920 × 1080 H.264/yuv420p MP4 generation after
  successful time-lapse frame capture.
- Added schema-v4 frame-capture and preview-processing metadata, typed still/video
  Library items, lazy native video playback, and constrained stream/download routes.
- Added serialized encoding, capture-priority ffmpeg suspension, restart-safe
  interruption handling, and mocked subprocess coverage.

### Decisions

- Original full-resolution JPEGs remain the production source and are never changed or
  deleted by preview generation.
- `images/preview_1080p.mp4` is a convenient review/download product. 4K or native
  production encoding remains an external-system task.
- Preview failure does not turn successful image capture into a failed capture mission.
  Interrupted jobs are not automatically retried after restart.

## 2026-07-26

### Live time-lapse exposure control

- Added `cameraq exposure`, `cameraq exposure auto`, and positive-seconds manual
  exposure commands backed by focused GET/PUT API endpoints.
- Made exposure a locked mutable mission value read immediately before every frame;
  the camera operation applies that snapshot without interrupting an in-flight capture.
- Advanced mission metadata to schema version 6 with append-only `exposure_changes`
  history while retaining the latest top-level and nested capture-setting values.
- Added deterministic tests for next-frame application, uninterrupted mission identity
  and frame numbering, CLI validation/reporting, API errors, logging, and metadata.

### Decisions

- Live exposure changes do not alter saved global defaults; they belong only to the
  running mission.
- Interval, gain, white balance, focus, and generic mutable-parameter machinery remain
  explicitly out of scope.

### Mission reliability and camera fault recovery

- Moved the real Picamera2/libcamera owner behind a spawned, restartable process with
  bounded IPC commands and a latest-frame preview bridge.
- Added exposure-aware capture deadlines, an independent mission progress watchdog,
  three bounded camera recovery attempts, missed-frame retry, and settings/exposure/
  preview restoration.
- Advanced mission metadata to schema version 5 with structured capture failures,
  recovery history, last-successful-frame data, terminal failure details, watchdog
  evidence, and completed/expected frame counts.
- Added failed-mission partial 1080p previews that retain the failed terminal state,
  resume interrupted partial encoding after restart, and appear as labeled playable/
  downloadable Library artifacts.
- Added deterministic mock-process tests for native-style hangs, exceptions, recovery
  exhaustion, restart failure, frame preservation/numbering, preview continuity, and
  legitimate 10-second exposure deadlines.

### Decisions

- Threads remain appropriate for mission scheduling and supervision, but cannot bound a
  native libcamera hang; only the camera-owner child process is disposable.
- Recovery retries the uncommitted frame number. Existing JPEGs are never overwritten,
  and preview generation never changes a failed mission into a completed mission.
