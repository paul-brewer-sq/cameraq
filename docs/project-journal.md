# Project Journal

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
