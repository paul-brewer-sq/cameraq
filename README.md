# cameraQ

cameraQ is an open-source Raspberry Pi imaging appliance for field photography, time-lapse, astronomy, wildlife, and future UAV applications. A Python backend owns the camera, capture jobs, mission storage, configuration, system monitoring, and logs. The browser is its control surface.

CameraQ capabilities include:

- Browser-based MJPEG preview with a backend-driven stateful control
- Optional browser-only Rule of Thirds preview overlay
- JPEG still capture with native automatic exposure or a fixed shutter time
- [Exposure Control V2](docs/adaptive-exposure.md) with native Auto, fixed Manual and experimental Adaptive time-lapse, saved plans and per-frame telemetry
- Nonblocking, interruptible time-lapse capture with duration-based planning, manual exposure, scheduled local-time start, countdown, remaining time, and ETA
- Automatic 1080p H.264 review video and downloads of existing verified 4K files
- Image and orientation settings shared by preview and saved media
- One timestamped mission per still capture or time-lapse run
- Browser Media Library for viewing/downloading still JPEGs and playing/downloading timelapse preview MP4s See the [Media Library guide](docs/media-library.md).
- Storage, Raspberry Pi system, power, and throttling status
- Persistent application logs and a bounded browser log view
- Explicit mock-camera mode for development without hardware

## December 2026 Maine field release

See the [field release notes](docs/maine-field-release.md) for the tagged revision, tested behaviors, field access, startup caveat, and rollback instructions.

## Platform

The supported hardware target is Raspberry Pi OS with Python 3, Picamera2, and one Raspberry Pi camera. The validated system is a Raspberry Pi 5 with an IMX477 HQ camera, Debian 13, Python 3.13.5, and Picamera2 0.3.36.

There is no frontend build, Node runtime, database, Docker container, OpenCV dependency, cloud service, or authentication layer.

## Install

Prefer Raspberry Pi OS/Debian packages so Picamera2 and its native libcamera bindings remain compatible:

```bash
sudo apt update
sudo apt install python3-flask python3-picamera2 python3-pil \
  python3-psutil python3-simplejpeg python3-pytest ffmpeg
```

The repository can run directly without installing the `cameraq` package.

## Appliance CLI

Install the cameraQ operator command into the normal shell `PATH`:

```bash
./scripts/install-cli.sh
```

The installer writes only the launcher at `/usr/local/bin/cameraq`; cameraQ itself
continues to run from this checkout. The launcher uses the repository's absolute source
path in Python isolated mode, so `cameraq` works from any directory even when that
directory contains an unrelated `cameraq.py` file or `cameraq/` package.

Start with the concise appliance command reference:

```bash
cameraq cli
```

Routine appliance commands are:

```bash
cameraq status
cameraq exposure
cameraq exposure auto
cameraq exposure 5
cameraq wifi status
cameraq wifi cameraq
cameraq wifi spatialq
cameraq restart
cameraq logs
cameraq logs -n 100
cameraq logs -f
cameraq git update
cameraq cli
```

`cameraq status` summarizes the application, camera, storage, memory, temperature,
power, mission, Wi-Fi, Internet, and UI URL. An intentionally offline cameraQ field
hotspot is healthy. The Wi-Fi switch commands always run the authoritative
`cameraq-mode` dry-run first, print reconnect instructions before changing `wlan0`,
and then delegate the privileged transition and rollback behavior to `cameraq-mode`.

While a time-lapse is running, `cameraq exposure` reports its mutable exposure and
`cameraq exposure auto` or `cameraq exposure SECONDS` changes the next frame without
restarting the mission. The in-flight frame completes with its original setting.

`cameraq git update` locates the service checkout regardless of the current directory,
refuses tracked local modifications, and performs only a fetch and fast-forward pull.
It does not install dependencies or restart the application.

See [cameraQ CLI](docs/CLI.md) for command behavior, exit status, installation, and the
advanced recovery commands.

## Install as a Service

Service mode is recommended for unattended operation. Stop any cameraQ process launched
from a terminal, then run this command from the repository root as your normal user:

```bash
./scripts/install-service.sh
```

The installer requests `sudo` when needed, installs a unit for the current checkout and
user, enables cameraQ at boot, and starts it immediately. The process is owned by systemd,
so it remains running after terminal and SSH sessions close and is automatically
restarted after an unexpected exit.

Common service commands are:

```bash
cameraq status
cameraq restart
cameraq logs
cameraq logs -f
```

Existing persistent and browser logging continues unchanged. Service stdout/stderr and
cameraQ INFO events are additionally available in the system journal. See
[Service Mode](docs/service-mode.md) for installation options, operating details,
updates, troubleshooting, and removal.

## Run Interactively

Real camera mode is the default:

```bash
./run-cameraq.sh
```

Explicit mock mode:

```bash
./run-cameraq.sh --mock
```

The equivalent module command is:

```bash
PYTHONPATH=src python3 -m cameraq
```

Open `http://cameraq.local:8080/` or `http://<raspberry-pi-address>:8080/`. Options include `--host`, `--port`, `--config`, and `--mock`.

Interactive mode is intended for development and diagnostics. The Flask development
reloader is always disabled. Run only one cameraQ process because the process owns the
single camera instance and port; do not use interactive and service modes concurrently.

Routine HTTP access records, normal application events, and low-level camera startup
diagnostics are intentionally quiet in the terminal. Warnings and failures that may need
operator attention continue to appear there, including tracebacks when available.

## Test

```bash
PYTHONPATH=src python3 -m pytest -q
```

Tests use the mock backend and temporary storage; they do not require a physical camera or real capture delays.

## Runtime Data

- Configuration: `config/cameraq.json`
- Captured missions: `data/missions/`
- Persistent log: `logs/cameraq.log`

The persistent log and browser Log pane retain normal `INFO` events such as preview
changes, captures, time-lapse progress, configuration updates, and application lifecycle
events. **Open Full Log** and **Download Log** include the current file and up to
three older generations, each rotated at 5 MiB. **Clear View** only affects the
current tab. At startup, the recent buffer reads up to 256 KiB of saved history.
Use browser Find in the full log to locate a mission ID, a worker phase or a traceback.

A camera timeout consumes its slot. After recovery the scheduler waits for the
next available slot on the original schedule. It retains the original end time,
shutter and Adaptive state. A retry gets the normal capture deadline even when
its first long exposure takes longer than camera reinitialization.

A mission contains metadata and uniquely numbered JPEGs:

```text
data/missions/2026-07-14_130952_full-resolution/
├── mission.json
├── images/
│   ├── frame_000001.jpg
│   ├── frame_000002.jpg
│   └── preview_1080p.mp4
└── logs/
```

Configuration and mission metadata use atomic file replacement. Captured media is never overwritten.

Each `Capture Still` request creates a dedicated `still` mission containing one
`frame_000001.jpg`. Each `Start Time-lapse` request creates a dedicated `timelapse`
mission whose numbering also begins at `frame_000001.jpg`. Completed, cancelled, and
failed missions are retained as immutable capture records and are never reused for new
media. Mission metadata records the mission type, start/end timestamps, terminal status,
frame count, settings, storage path, and errors.

Mission metadata uses schema version 8 and records the mission name and type, explicit
status, creation/scheduled/actual start/end/cancellation times, requested duration in
seconds and hours/minutes, capture span, interval, exposure, calculated requested and
actual frame counts, final mission state, resolution, camera and orientation settings,
storage path, frame-capture completion, preview-video processing state/path/timestamps,
live exposure-change history, structured capture failures and recovery attempts, last
successful frame, terminal failure code/message, partial-preview state, and whether a
run was stopped by the user and completed early. Fields that
do not apply are `null`. Schema-v2 field names such as
`requested_frame_count`, `frame_count`, `frames_captured`, `started_at`, and `ended_at`
remain available.

## Time-Lapse Workflow

Choose **Auto** for native metering, **Manual** for a fixed shutter, or experimental
**Adaptive** for changing light with an operator-set night ceiling. Choose the lens
for Manual or Adaptive. Set the interval, duration and start time. Press **Set Capture
Configuration**, verify **Camera Configuration**, then press **Begin Timelapse**.
Discard edits restores the saved plan. A scheduled or active mission keeps its own settings.
The previous Auto time-lapse used V1. Review old settings before starting from Control.
See [Exposure Control V2](docs/adaptive-exposure.md) for migration, timing and telemetry.
For a still, Manual temporarily applies the displayed shutter and restores auto afterward.
All other stills use native camera metering.
The Rule of Thirds overlay is browser-only.

The backend estimates capture opportunities using the greater of the interval and
the fixed shutter time as the planning cycle. It counts the initial opportunity
and subsequent slots strictly before the stop boundary. For example, a 40-minute
window at a 20-second interval has 120 nominal opportunities. Slow capture or
recovery can skip slots without extending the window. A frame that already started
can finish saving after the deadline. The planning rate defaults to 10 fps. The
automatic review MP4 uses 30 fps.

When capture completes, a mission with saved frames transitions to
`generating_preview`. One background worker runs ffmpeg with
the mission's `images/` directory as its working directory and creates
`images/preview_1080p.mp4`. Source JPEGs are never modified, moved, or deleted. The
preview is fixed at 1920 × 1080, H.264/yuv420p, with the full source frame scaled and
padded. After this preview, the appliance returns to Idle. Use CameraQ Studio
on Mac-mini2 for high-resolution production from the original JPEGs. The
[Media Library](docs/media-library.md) retains downloads of verified legacy 4K copies.

Stopping a running time-lapse is an early successful completion when at least one frame
has been saved. cameraQ stops scheduling new frames, allows an in-progress camera/file
operation to commit safely, records `completion_reason=user_stopped` and
`completed_early=true`, then uses the same `generating_preview` pipeline and Library
registration as a natural end. Repeated Stop requests are harmless. If Stop arrives
before any usable frame, the mission is retained as `cancelled`, preview state is
`not_available`, and metadata explains why no MP4 was queued.

Every real-camera capture crosses a spawned camera-worker process boundary. The worker
alone owns Picamera2/libcamera, so the mission supervisor can terminate the complete
native pipeline if a capture exceeds its exposure-aware deadline. cameraQ then enters
`recovering_camera`, waits approximately one second, starts a clean worker, reapplies
configuration, orientation, exposure and preview state. A timeout consumes its slot.
The replacement worker rejoins the original schedule.
Three bounded recovery attempts are allowed. Successful recovery returns the mission to
`running` without reusing a filename. Exhausted recovery preserves all committed JPEGs,
ends the mission as `failed`, and queues a visibly labeled partial 1080p preview when at
least one valid frame exists.

Time-lapse exposure verification uses the measured IMX477 mode and metadata from
the saved request. A control discrepancy on a responsive sensor skips that slot.
Four consecutive failures at default settings end the mission. An image write error
stops acquisition without camera restarts. See the [exposure measurements and
recovery policy](docs/exposure-response.md) for scope and field limitations.

Choose one **Start** option for each mission.

- **Now** begins when you press **Begin Timelapse**.
- **Delay** counts whole hours and minutes from Begin. Set only saves the choice.
- **Time of Day** uses the next occurrence of the chosen minute on the Raspberry Pi.
  Check **Today** or **Tomorrow**, the timezone and the expected finish before arming.
  A time that has already passed normally means tomorrow. During a repeated hour,
  the next future occurrence wins. Choose another minute if the Pi skips that time
  during a daylight-saving change.

The preview estimates the capture window if armed now. Begin fixes both timestamps
in the mission metadata. Duration measures elapsed time, excluding preview encoding.
The Pi runs the one-time schedule autonomously. You can disconnect, return to see
the live countdown or use **Cancel Scheduled Mission** before the first capture.
A restart restores armed timestamps even for missions created with the old date picker.
Review and set a new start option for any old unarmed dated configuration.

The primary area is state-driven: idle shows `Begin Time Lapse`; scheduled shows `Time
Lapse Scheduled` plus `Cancel Scheduled Mission`; running shows `Time Lapse in Progress`
plus `Stop Time Lapse`; stopping disables Stop and reports that the current capture is
finishing; generating reports video processing; and completed, completed early,
canceled, or failed shows `New Mission`. Invalid actions are hidden. Mission state also
appears in the header and uses the same neutral,
amber, blue, green, or error treatment as the Mission and Capture Settings cards. Normal
stop, cancel, preview-start, and delete buttons use a muted red; bright red is reserved
for faults.

Mission event logs use consistent local date/time formatting for scheduling, scheduled
start, cancellation, running stop, completion, and failure. Routine status polling does
not create user-facing log entries.

The status area shows the Raspberry Pi timezone name and UTC offset. A browser's
`datetime-local` value is intentionally interpreted as wall-clock time on the Raspberry
Pi, even when the browser is in another timezone.

The focal-length helper offers fixed 6, 8, 12, 16, and 25 mm choices. Its informational
recommendation uses a simple crop-factor version of the 500 rule:

```text
recommended maximum seconds = 500 / (5.6 × focal length in mm)
```

It never limits exposure input. TODO: replace this approximation with a more accurate
IMX477-specific model that accounts for pixel pitch, sensor position, and acceptable
trail size.

## JPEG Quality

Still captures and time-lapse frames use JPEG only. The shipped configuration selects
quality `100`, the highest setting accepted by both Picamera2 and Pillow in the current
stack. It is configured at `image.jpeg_quality` in `config/cameraq.json`, applied to
Picamera2 through `Picamera2.options["quality"]`, and passed to Pillow for the software
orientation and mock-camera save paths. Preview JPEGs use separate lower quality values
because they are transient stream frames, not saved captures.

## Media Library

Open **Media Library** from the control-page navigation or visit `/library`. Completed
still-capture JPEGs and generated timelapse preview MP4s, including user-stopped partial
runs that finalized successfully, are listed newest first. Every
card has a visible **Still** or **Video** badge. Still cards retain their thumbnail,
capture timestamp, exposure, resolution, size, original download, and confirmed-delete
behavior. Video cards show their creation time, 1920 × 1080 resolution, size, a
non-preloading HTML5 player, and a preview download action.
Filenames remain internal rather than occupying card space.
**Download Original** returns the stored JPEG unchanged. **Delete**
requires browser confirmation and removes only that original still image; cameraQ does
not provide image editing, annotation, zoom, or a custom still viewer. Individual
time-lapse JPEG frames remain organized in their mission folders and are not mixed into
the Library.

## Camera Behavior

cameraQ prefers an IMX477-validated dual-stream configuration: a full-resolution main stream for capture and a lower-resolution YUV stream for MJPEG preview. Preview can remain active during still and time-lapse capture.

The PiSP pipeline reliably applies 0-degree, 180-degree, and mirror transforms in hardware. On the validated IMX477, transpose-based hardware transforms did not preserve correct 90-degree and 270-degree semantics. cameraQ therefore rotates those preview frames and RGB still frames with Pillow. This produces consistent portrait preview and captured output but uses more CPU and memory.

Real-backend initialization failures remain visible as `camera_state=unavailable`. cameraQ never silently substitutes the mock camera. Capture deadlines and watchdog/restart policy are configurable in the `reliability` object in `config/cameraq.json`; the default manual-exposure budget includes five exposure periods plus a fixed margin, so legitimate long exposures do not produce false timeouts.

## Operational Limits

- Scheduled time-lapse state is persisted and restored after browser or application restart. If its start passed while cameraQ was offline, it can run only within the remaining original window.
- The countdown uses backend clock calibration but can still be briefly affected by network latency; the backend remains authoritative and `Starting…` may appear while scheduler state catches up.
- Mission duration accepts whole minutes in the UI. Sub-minute duration remains accepted only through legacy/internal duration or frame-count compatibility paths.
- Rendered-duration planning remains based on the configured legacy planning rate; the automatic preview encoder always uses 30 fps.
- An already-running time-lapse is not resumable after application restart or power loss; startup marks an interrupted running mission failed. Completed frames remain on disk.
- A normal completed-capture preview encode interrupted by restart is recorded as a
  preview failure. A failed mission's queued/processing partial preview is resumed after
  restart; a valid already-finished MP4 is accepted without being overwritten.
- Only one cameraQ process is supported. Filesystem persistence prevents duplicate starts among browser clients connected to that process, but is not a distributed multi-process lock.
- Long exposure availability and accuracy remain subject to the camera sensor and libcamera control limits. Unsupported values fail the mission with a logged camera error.
- The interface has no authentication and should be exposed only on a trusted local network.
- The included Flask server is sufficient for the v0.1 local appliance workflow, but it is not a hardened internet-facing server.
- Only one time-lapse or serialized capture operation can run at a time.
- Only one ffmpeg process runs at a time. If a still or new time-lapse starts while
  ffmpeg is active, encoding is suspended and resumed after camera work; queued preview
  jobs remain serialized.
- Full-resolution preview/capture load can trigger Raspberry Pi thermal limits without adequate cooling. cameraQ reports this condition but does not control enclosure cooling.
- Other applications, including camera sessions left open in Thonny, can prevent cameraQ from acquiring the camera.

See [hardware-validation.md](docs/hardware-validation.md) for the Raspberry Pi and IMX477 results.

## Naming

- Product display name: **cameraQ**
- Repository and Python package: `cameraq`
- Default hostname: `cameraq`
