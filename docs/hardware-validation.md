# cameraQ v0.1 Hardware Validation

## 2026-08-03 graceful-stop mock/ffmpeg validation

- Ran the Flask API with the mock camera, browser preview active, temporary mission
  storage, and the installed real FFmpeg 7.1.5 runtime.
- Stopped a 50-frame planned mission after three committed JPEGs. The Stop response
  reported `stopping`; an immediate repeated Stop observed the already-advanced
  `generating_preview` state and did not create another queue entry.
- The mission completed with three retained frame files,
  `completion_reason=user_stopped`, `user_stopped=true`, `completed_early=true`, an
  actual completion timestamp, and `preview_video_state=completed`.
- Real ffmpeg produced a valid 47,330-byte `preview_1080p.mp4`; `/api/media` exposed it
  as `Timelapse Preview · Stopped Early` with the early-completion fields.
- Preview remained active, the encoder enqueue wrapper observed exactly one enqueue for
  the stopped mission, and a subsequent three-frame mission completed naturally with a
  second distinct one-time encode. The camera returned to `previewing` with
  `timelapse_active=false`.
- Physical-camera validation should still confirm a Stop during a long IMX477 exposure
  and filesystem write. The automated blocked-capture test covers the synchronization
  and no-abort contract independently of hardware.

## Environment

- Date: 2026-07-14
- Device: Raspberry Pi 5 Model B Rev 1.0
- OS: Debian 13 (trixie), aarch64
- Kernel: 6.18.34+rpt-rpi-2712
- Python: 3.13.5
- Picamera2: 0.3.36
- libcamera: 0.7.1+rpt20260609
- rpicam-apps: 1.12.0
- Camera: Sony IMX477, 4056 x 3040, 12-bit

## Results

- Real-camera startup detected the IMX477 and selected its 4056 x 3040 raw sensor mode.
- The application remained available and reported `camera_state=unavailable` when another process owned the pipeline.
- No automatic fallback to mock mode occurred.
- The default dual-stream pipeline delivered a valid, nonblank 1280 x 720 MJPEG preview.
- Preview stop and restart completed without creating another Picamera2 instance.
- A nonblank 4056 x 3040 JPEG still was captured while preview remained active.
- A three-frame, two-second-interval time-lapse completed while preview remained active.
- During the original v0.1 validation, one mission contained an existing still plus three time-lapse frames with `frames_captured=4` metadata. That reuse behavior predates the Mission Management Polish sprint; current capture actions create separate still and time-lapse missions, covered by automated lifecycle regression tests.
- Preview remained active after the time-lapse completed.
- Rotation 0 and 180 worked in the PiSP hardware transform.
- Horizontal and vertical mirror captures were visually verified through the PiSP hardware transform.
- The validated PiSP transpose transforms did not provide correct 90/270 visual semantics. The hybrid Pillow path produced consistent 720 x 1280 preview and 3040 x 4056 still output at clockwise 90 degrees.
- SIGINT shutdown stopped preview, released Picamera2, and flushed logs. Device-owner inspection showed no remaining cameraQ process.

## Thermal and power observations

The Pi began validation around 77-78 degrees Celsius with historical frequency-cap, throttle, and soft-temperature events already recorded (`get_throttled=0xe0000`).

During the default YUV dual-stream three-frame time-lapse, temperature reached 80.4 degrees Celsius without a current throttle or soft-temperature-limit flag. After additional RGB-backed software-orientation validation, temperature reached 82.0 degrees Celsius and `get_throttled=0xe0008`, indicating the current soft-temperature limit. Five seconds after restoring rotation 0 and stopping preview, temperature was 81.0 degrees Celsius and the current flag cleared back to `0xe0000`.

cameraQ reports these current and historical bits through `/api/system/status`. Enclosure control and cooling automation remain outside v0.1. Sustained deployment should use adequate passive or active cooling.

## Contention observation

A Thonny Python backend left open from an earlier session owned the camera pipeline and initially prevented validation. cameraQ reported the failure without terminating the application. Operators should close other camera applications before starting cameraQ.

## Commands used

Environment and dependency inspection:

```bash
python3 --version
python3 -m pip list --format=freeze
apt-cache policy python3-flask python3-pytest python3-picamera2
rpicam-hello --list-cameras
rpicam-hello --version
vcgencmd get_throttled
vcgencmd measure_temp
sudo apt-get install -y python3-flask python3-pytest
```

Contention diagnosis and approved cleanup:

```bash
sudo fuser -v /dev/media0 /dev/media2 /dev/video0
ps -fp 1332,1341,18781,31394
kill -TERM 18781
```

Application runs:

```bash
./run-cameraq.sh --mock --host 127.0.0.1 --port 8080
./run-cameraq.sh --host 127.0.0.1 --port 8081
./run-cameraq.sh --mock --host 0.0.0.0 --port 8080
```

The hardware workflow used `curl` requests against these endpoints:

```bash
curl http://127.0.0.1:8081/api/camera/status
curl http://127.0.0.1:8081/api/system/status
curl -X POST http://127.0.0.1:8081/api/camera/preview/start
curl --max-time 2 http://127.0.0.1:8081/api/camera/preview/stream -o /tmp/cameraq-stream.bin
curl -H 'Content-Type: application/json' -d '{"name":"imx477-validation"}' http://127.0.0.1:8081/api/missions
curl -X POST http://127.0.0.1:8081/api/camera/capture
curl -H 'Content-Type: application/json' -d '{"interval_seconds":2,"frame_count":3}' http://127.0.0.1:8081/api/timelapse/start
curl http://127.0.0.1:8081/api/timelapse/status
curl -X POST http://127.0.0.1:8081/api/camera/preview/stop
curl -X PUT -H 'Content-Type: application/json' -d '{"rotation":90,"horizontal_mirror":false,"vertical_mirror":false}' http://127.0.0.1:8081/api/config/orientation
curl -X PUT -H 'Content-Type: application/json' -d '{"rotation":0,"horizontal_mirror":true,"vertical_mirror":false}' http://127.0.0.1:8081/api/config/orientation
curl -X PUT -H 'Content-Type: application/json' -d '{"rotation":0,"horizontal_mirror":false,"vertical_mirror":true}' http://127.0.0.1:8081/api/config/orientation
curl -X PUT -H 'Content-Type: application/json' -d '{"rotation":0,"horizontal_mirror":false,"vertical_mirror":false}' http://127.0.0.1:8081/api/config/orientation
```

Automated and browser validation:

```bash
PYTHONPATH=src python3 -m pytest -q
python3 -m py_compile $(find src/cameraq -name '*.py' -print)
node --check src/cameraq/static/app.js
git diff --check
chromium --headless --no-sandbox --disable-gpu --hide-scrollbars --virtual-time-budget=3500 --window-size=1440,1000 --screenshot=/tmp/cameraq-desktop.png http://127.0.0.1:8080/
chromium --headless --no-sandbox --disable-gpu --hide-scrollbars --virtual-time-budget=3500 --window-size=390,844 --screenshot=/tmp/cameraq-mobile.png http://127.0.0.1:8080/
```

Each interactive server was stopped with `Ctrl+C`; the final device-release check used `sudo fuser -v /dev/media0 /dev/media2`.

## 2026-07-19 Operational UX sprint validation

- The complete automated suite passed with 46 tests.
- Mock-mode polling produced no terminal access records while normal startup, preview,
  time-lapse, cancellation, and shutdown events remained available through `/api/logs`
  and `logs/cameraq.log`.
- Two independent HTTP clients observed the same preview, time-lapse, remaining-time,
  and ETA state. Preview was stopped and restarted during an active time-lapse without
  interrupting the capture job.
- A three-frame mock time-lapse completed with a backend ETA and nonnegative countdown.
- Firefox headless rendering confirmed the three-button primary control row, inactive
  red controls, and the Remaining Time and ETA readouts. The installed Chromium 149
  build could not run headless because it injects an unsupported
  `--no-decommit-pooled-pages` flag.
- The real IMX477 was detected at 4056 x 3040, delivered a 1280 x 720 MJPEG stream, and
  completed a two-frame, two-second-interval time-lapse while preview remained active.
  Both JPEGs were nonempty 4056 x 3040 images, and the camera released cleanly.
- After native logger configuration, real-camera startup and routine polling were quiet
  in the terminal. Camera initialization successes and normal capture progress remained
  in the persistent and browser-visible logs.

## 2026-07-20 Usability sprint validation

- The expanded mock-backend suite passed with 59 tests, covering immediate and scheduled
  starts, future/past validation, scheduled-to-running transition, cancellation,
  duplicate prevention, refresh/restart persistence, exposure validation and reset,
  schema version 2 mission metadata, and Capture Library list/thumbnail/download/delete.
- Python byte compilation, Vanilla JavaScript syntax checks for both browser scripts, and
  whitespace validation passed.
- Physical IMX477 validation of long manual exposures and JPEG quality 100 remains to be
  performed on the Raspberry Pi. The implementation uses Picamera2 `ExposureTime`,
  `FrameDurationLimits`, and the existing JPEG quality option; sensor/libcamera limits
  remain authoritative.

## 2026-07-20 Time-lapse state-visibility sprint validation

- Automated mock-backend coverage validates hours/minutes conversion, automatic frame
  calculation, validation boundaries, duration/video estimates, schema version 3
  metadata, server countdown data, fake-clock scheduled transition, cancellation,
  running stop, terminal-to-idle New Mission, refresh, and multi-client consistency.
- The historical `frame_count` curl command above remains accepted for schema-v2 client
  compatibility. New clients send `duration_hours` and `duration_minutes`.
- Browser source-contract coverage verifies the live estimate controls, one-second
  countdown/`Starting…` transition, mission status badge mapping, separate cancel/stop
  actions, and shared muted-red action variables.
- Physical Raspberry Pi validation of the refined countdown/action flow and muted-red
  contrast remains pending. The backend camera cadence is unchanged.

## 2026-07-25 1080p preview-video sprint validation

- The 127-test automated suite passed with ffmpeg subprocesses mocked. Coverage includes
  the exact 1080p H.264/yuv420p scale/pad/fast-start command, success and failure
  metadata, missing ffmpeg, valid-output reuse, interrupted processing, serialization,
  capture-priority pause/resume, typed Library listing, MP4 range/download responses,
  and traversal rejection.
- No automated test performs a real encode. Raspberry Pi validation should confirm
  ffmpeg runtime availability, elapsed time, thermal/power behavior, browser playback,
  and pause/resume behavior during a subsequent real capture.
- The production encoder remains deliberately limited to 1920 × 1080. Native/4K
  production mastering is deferred to an external system.
