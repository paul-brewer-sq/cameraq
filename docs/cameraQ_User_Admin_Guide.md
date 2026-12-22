# cameraQ User & Administrator Guide

**Status:** Authoritative operational guide

**Applies to:** cameraQ v0.1 on the validated Raspberry Pi appliance

**Last updated:** 2026-07-25

This guide explains how to operate, maintain, and recover a cameraQ node. It is intended for field
users, system administrators, and developers who need to understand normal operation. Engineering
design rationale is maintained separately in [NETWORK_MODES.md](NETWORK_MODES.md),
[NETWORK_RECOVERY.md](NETWORK_RECOVERY.md), and [architecture.md](architecture.md).

> **Security notice:** cameraQ v0.1 has no web authentication and serves HTTP, not HTTPS. Use it
> only on a trusted LAN or the private cameraQ hotspot. Anyone who can reach the web interface can
> operate the camera and delete still images from the Media Library.

## 1. Introduction

### 1.1 What cameraQ is

cameraQ turns a Raspberry Pi and camera module into a browser-controlled imaging appliance. The
Raspberry Pi owns the camera, capture timing, files, configuration, system monitoring, and logs.
A laptop or tablet supplies the user interface; no monitor, keyboard, desktop session, cloud
account, or mobile app is required during normal operation.

cameraQ v0.1 provides:

- live MJPEG preview;
- full-resolution JPEG still capture;
- immediate or scheduled time-lapse capture;
- automatic or manual time-lapse exposure;
- image-size, JPEG-quality, rotation, and mirror controls;
- persistent mission folders and metadata;
- a browser Media Library for still images and timelapse preview videos;
- storage, temperature, CPU, memory, camera, and power/throttling status; and
- persistent application and service logs.

### 1.2 Primary use cases

| Use case | Typical operation |
|---|---|
| Field photography | Join the cameraQ hotspot, preview composition, capture stills, download selected images |
| Time-lapse | Set interval, exposure, duration, and optional future start; monitor progress and retrieve mission files |
| Astronomy | Use manual exposure and the focal-length guideline, verify focus/composition with Preview, schedule a mission |
| Wildlife or remote observation | Start a scheduled or immediate mission, disconnect the browser, return later to review state and files |
| Bench development and maintenance | Use Development Mode for Internet, SSH, Git, package access, logs, and testing |

cameraQ does not record native-resolution video. A successful time-lapse preserves its
original JPEG sequence and automatically creates a lightweight 1920 × 1080 H.264 review
MP4. The Pi returns to Idle after the preview. Use CameraQ Studio on Mac-mini2
for high-resolution production from the originals.

### 1.3 High-level system architecture

```text
Laptop or tablet browser
          |
       HTTP :80
          |
        Nginx
          |
 cameraQ service :8080
    |        |        |
 Picamera2  Missions  Status/logs
    |        |
 IMX477   Filesystem storage
```

Nginx is the normal browser entry point. The Python cameraQ service controls the camera and stores
media. systemd keeps services running across logout and reboot. NetworkManager provides either
infrastructure Wi-Fi (Development Mode) or the cameraQ access point (Field Mode). Avahi publishes
`cameraq.local` on networks that support mDNS.

### 1.4 Typical hardware configuration

The validated reference system is:

| Component | Reference configuration |
|---|---|
| Computer | Raspberry Pi 5 Model B |
| Camera | Raspberry Pi HQ Camera with Sony IMX477 sensor |
| Operating system | Debian 13 / Raspberry Pi OS family, 64-bit |
| Networking | `wlan0` managed by NetworkManager; optional independent Ethernet |
| Storage | System storage containing the cameraQ checkout and `data/missions/` |
| Cooling | Adequate passive or active cooling for sustained full-resolution capture |
| Control device | Laptop or tablet with Wi-Fi and a modern browser |
| Power | Stable Raspberry Pi-compatible supply or field battery/UPS sized for camera and peak load |

Other camera modules or Raspberry Pi models may work but are not equivalent to the validated
baseline until preview, still, time-lapse, thermal, and restart behavior have been tested.
The `ffmpeg` Debian package is a runtime dependency for timelapse preview generation;
without it, frame capture still succeeds but the mission records a preview-generation
warning.

## 2. Quick Start

This section assumes an administrator has already commissioned the node. A normal user should be
able to reach and test the camera in less than five minutes.

### 2.1 Choose a connection

| Situation | Connect the laptop/tablet to | Open in the browser |
|---|---|---|
| Development bench or trusted LAN | The same `SpatialQ` Wi-Fi used by the Raspberry Pi | `http://cameraq.local` |
| Field, no router required | Wi-Fi SSID `cameraQ` | `http://10.42.0.1` or `http://cameraq.local` |

The default Field hotspot password is `cameraQ123`. Administrators may change it; use the
deployment-specific credential when the default no longer applies.

If `cameraq.local` does not resolve, use the numeric address. Field Mode always uses `10.42.0.1`.
Development Mode receives an address from the local router; an administrator can find it with
`cameraq-mode status`.

### 2.2 Connect from a laptop

**Development Mode**

1. Join `SpatialQ` on the laptop.
2. Open `http://cameraq.local`.
3. Confirm the header shows **Connected** and the Camera badge does not show **Unavailable**.

**Field Mode**

1. Join Wi-Fi SSID `cameraQ` using the provisioned password.
2. If the operating system says the network has no Internet, choose to remain connected.
3. Open `http://10.42.0.1`.

### 2.3 Connect from a tablet

1. Open the tablet's Wi-Fi settings and join `SpatialQ` or `cameraQ` as appropriate.
2. In Field Mode, accept **Use Without Internet**, **Stay Connected**, or the equivalent prompt.
3. Open Safari, Chrome, or another current browser and visit `http://10.42.0.1`.
4. If the tablet silently returns to cellular or another Wi-Fi network, disable automatic network
   switching temporarily and rejoin `cameraQ`.

The layout adapts to narrower screens. The panel navigation near the top scrolls directly to
Camera, Image, Orientation, Capture Settings, Storage Status, System Status, and Log.

### 2.4 First preview

1. Check that the Camera panel says **Detected**.
2. Select **Start Preview**.
3. Wait for the **LIVE** marker and an image.
4. Optionally enable **Rule of Thirds** in Preview overlays for composition.
5. Adjust the camera/lens physically. Select **Stop Preview** when continuous preview is not needed.

Preview can remain active during still and time-lapse capture, but stopping it reduces network and
processing load.

### 2.5 First still image

1. Start Preview and compose the image.
2. Set Exposure Time to `0` for automatic exposure or a positive number of seconds for a manual
   still exposure.
3. Select **Capture Still** once.
4. Wait for the capture notification. A long manual exposure keeps the request open for at least
   the exposure duration.
5. Open **Media Library** and select **Refresh** if the new image is not already shown.
6. Select **Download Original** to save the JPEG to the laptop or tablet.

### 2.6 First time-lapse

For a one-minute functional check:

1. In **Capture Settings**, set Capture Interval to `5`, Exposure Time to `0`, Hours to `0`, and
   Minutes to `1`.
2. Leave Mission start set to **Start immediately**.
3. Confirm the estimate shows 12 frames, approximately 1.2 seconds at the legacy
   10 fps planning rate, and 0.4 seconds for the fixed 30 fps preview.
4. Select **Save Capture Settings**.
5. Select **Begin Time Lapse**.
6. Watch Progress, Remaining Time, and ETA. Completion should occur after approximately 55 seconds
   of capture span because the first frame occurs immediately at time zero.

The mission creates JPEGs in `data/missions/<timestamp>_timelapse/images/`, then shows
**Generating Preview** while it creates `preview_1080p.mp4`. Wait for **Completed**, open
the Media Library, and play or download the video there.

If a capture fails or exceeds its exposure-aware deadline, the mission changes to
**Recovering Camera**. cameraQ replaces the isolated Picamera2/libcamera worker,
reapplies the current configuration and exposure, and retries the missed frame up to
three times. A successful recovery returns to **Capturing**. Exhausted recovery leaves
the mission **Failed**, preserves every committed JPEG, and creates a visibly labeled
partial preview when at least one frame exists.

## 3. Networking

cameraQ has two supported Wi-Fi modes. Only one owns `wlan0` at a time.

### 3.1 Development Mode

Development Mode joins a saved infrastructure network, normally `SpatialQ`.

```text
Laptop or tablet
       |
 SpatialQ Wi-Fi
       |
    cameraQ
```

Use Development Mode for:

- SSH administration;
- Internet, DNS, package installation, Git, and Codex access;
- software updates and testing;
- normal operation where a trusted router is available.

The Raspberry Pi receives its IPv4 address, gateway, and DNS through DHCP. cameraQ remains
available at `http://cameraq.local` and usually at `http://<development-ip>`.

Typical workflow:

1. Connect the user device to `SpatialQ`.
2. Confirm `cameraq-mode status` reports Development.
3. Operate cameraQ or perform maintenance.
4. Before leaving the bench, switch to Field if the next deployment will not have `SpatialQ`.

### 3.2 Field Mode

Field Mode turns the Raspberry Pi into a self-contained Wi-Fi access point.

```text
Laptop or tablet
       |
 cameraQ hotspot
       |
 Raspberry Pi
```

Default Field network:

| Setting | Value |
|---|---|
| Connection profile | `cameraQ-Hotspot` |
| SSID | `cameraQ` |
| Default password | `cameraQ123` |
| Raspberry Pi address | `10.42.0.1/24` |
| Client DHCP pool | `10.42.0.10` through `10.42.0.250` |
| Browser URLs | `http://cameraq.local`, `http://10.42.0.1` |
| Internet | None by design |

Field Mode does not share an Ethernet or cellular Internet connection. It does not provide a
captive portal or general DNS server. The no-Internet warning shown by many phones and tablets is
normal.

### 3.3 Switching modes

Only administrators with SSH or console access can switch modes:

```bash
cameraq-mode dev --dry-run
sudo cameraq-mode dev

cameraq-mode field --dry-run
sudo cameraq-mode field
```

A real switch normally disconnects the current SSH session. The switch continues under systemd.
Move the laptop/tablet to the target Wi-Fi and reconnect. Do not cancel a transition merely because
SSH disappeared.

### 3.4 Automatic rollback

Before changing Wi-Fi, cameraQ arms an independent rollback. It then validates the complete target:

| Target | Success requirements |
|---|---|
| Development | Correct profile, usable DHCP address, default route, full NetworkManager connectivity, DNS, and configured HTTPS checks |
| Field | Correct AP profile and address, AP radio mode, DHCP, cameraQ, Nginx, Avahi, and local HTTP |

If Development cannot be validated, the `cameraQ` hotspot returns automatically. If a switch from a
working Development connection to Field fails, the previous Development connection is restored
when possible. The mechanism continues even if the client changes networks or SSH closes.

At boot, cameraQ restores the last successfully selected mode. If saved Development cannot be
reached during boot, Field Mode is used for recovery for that boot; the Development preference is
kept for a later retry.

## 4. Web Interface

cameraQ has two pages:

1. the **Control page** at `/`; and
2. the **Media Library** at `/library`.

Control checks status every 1.5 seconds while visible. **Degraded** means a
check took at least 1.5 seconds or failed once. **Disconnected** means two
consecutive failed checks. Each read has a four-second deadline. A healthy
response restores **Connected**. System, configuration and log reads are
independent. A hidden Control tab releases its own feed and resumes on return.
Use Stop Preview to switch off the shared preview encoder for everyone.

State belongs to the Raspberry Pi, not one browser. Multiple browsers see the same preview,
mission, and time-lapse state. An action from one browser affects all connected users.

> **SCREENSHOT PLACEHOLDER — Current Control page**
>
> Target asset: `docs/assets/cameraq-control-page.png`
>
> Add a desktop and a tablet capture after the next UI visual freeze. The existing
> `docs/assets/cameraqUI.png` is an obsolete concept and must not be used as an operational image.

### 4.1 Control page header and navigation

| Item | Purpose and expected behavior | Caution |
|---|---|---|
| cameraQ wordmark | Returns to the Preview area | It does not reset state |
| Connection badge | Shows the health of the Control status check | **Disconnected** can mean Wi-Fi changed, service stopped, or browser lost the node |
| Camera badge | Summarizes camera availability and activity | **Unavailable** is a real hardware/backend fault; cameraQ does not silently use a mock camera |
| Mission badge | Shows Ready, Scheduled, Capturing, Generating Preview, Completed, Canceled, or Failed | Mission state is shared across browsers |
| Power badge | Shows clean, current, or historical Raspberry Pi power/throttling status | This is not a battery charge gauge |
| Version label | Shows the running cameraQ version | Restart the service after an update to load new code |
| Panel navigation | Scrolls to each Control-page panel | It does not open separate settings pages |
| Media Library | Opens still images and generated timelapse videos | Individual time-lapse frames are not listed there |

### 4.2 Preview and primary capture controls

| Control/readout | Purpose | Normal workflow | Caution |
|---|---|---|---|
| Preview frame | Displays the live MJPEG stream | Start Preview, wait for LIVE, compose/focus | It is a lower-resolution monitoring stream, not the saved still |
| Resolution label | Shows preview dimensions, normally 1280 × 720 | Use as a diagnostic readout | Saved image resolution is configured separately |
| LIVE marker | Confirms the backend preview is active and frames are loading | Expect it after Start Preview | If it stays absent, inspect Camera and Log panels |
| Rule of Thirds | Immediately toggles a composition grid over the displayed image | Enable for composition; disable for an unobstructed preview | Browser-only and off by default; it never appears in stills or time-lapse frames |
| Start/Stop Preview | Toggles the global preview stream | Start for composition; stop to reduce load | One user stopping it stops it for every browser |
| Capture Still | Captures one full-resolution JPEG | Compose, select once, wait for success, review in Library | Disabled while a time-lapse is scheduled/running or camera is unavailable |
| Begin Time Lapse | Starts with the currently displayed Capture Settings | Validate estimates, save settings, begin | A second time-lapse cannot start while one is scheduled/running |
| Time Lapse Scheduled / In Progress | Status-only primary button during an active job | Monitor the Capture Settings panel | It is intentionally not another start button |
| Generating Preview | Confirms frame capture is complete while ffmpeg creates the review MP4 | Another capture may start; cameraQ pauses encoding while the camera is active |
| Cancel Scheduled Mission | Cancels before the first frame | Select once and wait for Canceled state | Canceled mission metadata remains on disk |
| Stop Time Lapse | Requests a clean early completion | Select once; wait through Stopping and video generation to Completed Early | An in-progress frame may finish; saved frames remain on disk |
| New Mission | Appears after Completed, Canceled, or Failed to return to a ready state | Select before planning another mission | It creates a manual mission record; v0.1 still/time-lapse actions create their own capture mission folders |

### 4.3 Camera panel

The Camera panel is read-only.

| Readout | Meaning |
|---|---|
| Model | Detected camera model, such as `imx477` |
| State | Idle, Previewing, Capturing, Timelapse, Error, or Unavailable |
| Mode | Sensor/libcamera mode selected by the backend |
| Resolution | Configured saved-image dimensions |
| Preview | Active or Stopped |
| Capture path | Backend capture strategy, normally Dual Stream on the validated camera |
| Inline error | Camera initialization or runtime failure detail |

If Camera says **Unavailable**, application and network functions remain available for diagnosis,
but capture controls are disabled.

### 4.4 Image panel

| Control | Purpose and valid range | Caution |
|---|---|---|
| Width | Saved JPEG width, 64–8192 pixels | The numeric range is broader than any one sensor; unsupported hardware combinations can fail |
| Height | Saved JPEG height, 64–8192 pixels | Larger images increase capture time, memory, and storage use |
| Format | JPEG | JPEG is the only v0.1 format |
| JPEG quality | 1–100 | Higher quality produces larger files; the reference default is 100 |
| Apply Image Settings | Validates, applies to the camera, and persists settings | Disabled during an active time-lapse; wait for confirmation before capturing |

If hardware rejects new image settings, cameraQ attempts to restore the prior configuration and
reports the failure. Verify Preview before beginning a long mission after any change.

### 4.5 Orientation panel

| Control | Purpose | Caution |
|---|---|---|
| Rotation | 0°, 90°, 180°, or 270° clockwise output | 90°/270° use software rotation on the validated IMX477 and require more CPU/memory |
| Horizontal mirror | Flips left-to-right | Combine transformations only after a test still confirms the intended result |
| Vertical mirror | Flips top-to-bottom | Same caution as horizontal mirror |
| Apply Orientation | Applies and persists the displayed transformation | Disabled during an active time-lapse |

Rotation and mirror settings affect preview and saved media. Make a test still after changing them;
do not assume a preview alone proves the saved orientation.

### 4.6 Mission panel

| Control/readout | Purpose | Caution |
|---|---|---|
| Mission status | Shows the current mission identifier and lifecycle state | Completed, canceled, and failed mission folders are retained |
| Mission name | Accepts up to 100 characters for a manual mission record | v0.1 Capture Still and Begin Time Lapse create dedicated default-named capture missions instead of adding to this manual mission |
| New Mission | Creates the manual mission and resets a terminal time-lapse state | Disabled while a time-lapse is active |

Mission folder names contain local date/time plus a safe slug. Media is never overwritten; a
numeric suffix is added if two mission names would collide.

### 4.7 Capture Settings panel

#### Inputs and actions

| Control | Purpose and expected behavior | Caution |
|---|---|---|
| Capture Interval | Seconds between frame opportunities; 0.1–86400 | Must be at least as long as Exposure Time when beginning a time-lapse; it does not limit still capture |
| Exposure Time | Shared still/time-lapse exposure in seconds; `0` means automatic | Sensor/libcamera limits still apply; unsupported long exposures fail capture |
| Mission Duration Hours | Whole hours, zero or greater | Hours and Minutes together must be greater than zero |
| Mission Duration Minutes | Whole minutes, 0–59 | Sub-minute mission duration is not available in the current UI |
| Estimated frames | `max(1, floor(duration / interval))` | It is calculated, not manually entered |
| Estimated mission duration | Requested capture window | The final frame is normally before the exact end of the window |
| Estimated video duration | Legacy planning estimate at the configured rate, normally 10 fps | The automatic preview is always encoded at 30 fps |
| Lens focal length | 6, 8, 12, 16, or 25 mm choice for an astronomy guideline | It does not configure the physical lens or constrain exposure |
| Star-trail guideline | Approximate `500 / (5.6 × focal length)` seconds | Informational approximation, not an IMX477 guarantee |
| Start | Now, Delay or Time of Day | Begin Timelapse arms one mission using the Raspberry Pi clock |
| Scheduled start | Delay hours and minutes or Pi local clock time | Verify Today or Tomorrow, zone and finish before arming |
| Save Capture Settings | Persists interval, duration, and exposure defaults | Saving permits Exposure Time to exceed Capture Interval for still use; Begin Time Lapse rejects that combination |

cameraQ captures the first time-lapse frame immediately when a mission begins, then spaces later
frames by Capture Interval. For 40 minutes at 20 seconds, it requests 120 frames; the last is
scheduled at 39 minutes 40 seconds.

Capture Still uses the Exposure Time currently displayed in the browser, even before Save Capture
Settings is selected. Save Capture Settings persists the value for refresh/restart and for API
clients that omit an exposure override. After a positive still exposure, cameraQ restores automatic
exposure so Preview is not left locked in manual mode. If the saved exposure exceeds the interval,
Capture Still remains available; selecting Begin Time Lapse reports `Timelapse Capture Interval
must be greater than or equal to Exposure Time.`

#### Job readouts

| Readout | Meaning |
|---|---|
| State | Idle, Scheduled, Capturing, Stopping, Generating Preview, Completed, Canceled, or Failed |
| Progress | Captured frames / calculated total frames |
| Elapsed | Time since actual capture began |
| Scheduled start | Full future start in Raspberry Pi local time |
| Starts in | Browser countdown calibrated from the Raspberry Pi clock |
| Appliance clock | Raspberry Pi timezone and UTC offset |
| Remaining Time | Backend estimate for the active run |
| Estimated Completion Time (ETA) | Expected local completion time |
| Last frame | Timestamp of the most recent saved frame |
| Destination | Mission directory containing metadata and images |
| Progress bar | Visual completion fraction |

A scheduled mission is stored by the backend and survives browser closure or application restart.
If its time passes while cameraQ is offline, it starts when the service returns. A running mission
does not resume after application restart or power loss; it is marked Failed and completed frames
remain on disk.

After successful frame capture, **Generating Preview** does not mean the camera is still
capturing. The camera is released and the ffmpeg worker runs asynchronously. If a new
still or time-lapse starts, cameraQ suspends ffmpeg until camera work finishes. Only one
preview encode runs at a time.

### 4.8 Storage Status panel

| Readout | Meaning |
|---|---|
| Status | Healthy, Low space, or Unavailable |
| Path | Configured mission root, normally `data/missions` |
| Total / Used / Free | Filesystem capacity containing that path |
| Utilized / bar | Percent used on that filesystem |

The default low-space warning threshold is 1 GiB free. It is a warning, not a reservation and not a
guarantee that a mission will fit. Estimate a long mission using a representative JPEG size
multiplied by Estimated frames, then include safety margin.

### 4.9 System Status panel

| Readout | Meaning and action |
|---|---|
| Hostname | Normally `cameraq`; used for `cameraq.local` |
| Uptime | Time since Raspberry Pi boot |
| CPU temperature | Current SoC temperature when supported; investigate sustained high values |
| CPU | Recent processor utilization |
| Memory | Current RAM utilization |
| Disk | Same mission-filesystem utilization summarized as a percentage |
| Camera service | Camera backend state, not systemd's unit state |
| Power | Clean, Active warning, Historical warning, or Unavailable from `vcgencmd get_throttled` |

An **Active warning** can mean current undervoltage, frequency limiting, throttling, or soft
temperature limiting. **Historical warning** means one occurred since boot even if the immediate
condition cleared. This readout does not report a battery percentage.

### 4.10 Log panel and footer

| Control/readout | Purpose | Caution |
|---|---|---|
| Log list | Shows up to 200 recent user-relevant entries with time, level, source, and message | Routine polling and access requests are intentionally quiet |
| Severity | Show all events, info, warnings or errors | Critical events appear under Error |
| Auto-scroll | Follow incoming events | Scrolling back pauses updates. Re-enable to catch up |
| Copy Log | Copy every displayed entry including multiline messages | Applies the current severity filter |
| Open Full Log | Open saved diagnostic text in a new tab | Use browser Find for a frame number or mission ID |
| Download Log | Save a timestamped text file of retained records | Contains mission details, so review before sharing |
| Clear View | Clear the display for this tab | It does not delete `logs/cameraq.log` or the system journal |
| Footer hostname | Confirms the node name | Useful when operating more than one node |
| Footer CPU/RAM | Compact live load readout | Use the System panel for fuller context |
| Notifications | Temporary success/error message after actions | A notification disappearing does not erase the corresponding log entry |

### 4.11 Media Library page

Open **Media Library** from the Control page or visit `/library`.

> **SCREENSHOT PLACEHOLDER — Current Media Library**
>
> Target asset: `docs/assets/cameraq-capture-library.png`
>
> Capture both a populated desktop view and a narrow tablet view after the next UI visual freeze.

| Control/readout | Purpose and expected behavior | Caution |
|---|---|---|
| cameraQ wordmark | Returns to the Control page | Browser Back also works |
| Back to Camera | Returns to the Control page | Does not stop Preview or an active mission |
| Refresh | Reloads the newest still/video list | Use after capturing or encoding in another browser |
| Media badge | Clearly identifies each item as Still or Video | Individual timelapse JPEGs are intentionally omitted |
| Capture timestamp | Two-line date and local time anchoring each card | Uses the browser's locale-aware display formatting |
| Thumbnail | Lightweight preview generated from the saved JPEG | It is not the original file |
| Exposure | Still exposure in seconds, such as `0 s`, `0.5 s`, or `2 s` | Older captures without exposure metadata display an em dash |
| Exposure badge | Compact badge on manual-exposure thumbnails, using milliseconds below one second | Automatic exposures omit the badge to keep the image clear |
| Resolution | Actual stored image dimensions | Can differ after 90°/270° rotation |
| File size | Original JPEG size |
| Download Original | Downloads the stored JPEG without modification | On tablets, find it in the browser Downloads or Files location |
| Delete | Requests confirmation, then deletes that original still image | Irreversible; download/back up first |
| Video player | Plays the generated 1080p MP4 with native browser controls | `preload=none` avoids loading every full video on page open |
| Download Preview | Downloads the H.264 MP4 | It is a review product, not the full-resolution production master |

The Library lists completed still-capture JPEGs and successful timelapse preview MP4s,
newest first. Filenames remain internal for routing and are not displayed on cards.
Original time-lapse frames remain in their mission folders and must be retrieved through
SSH/SFTP/rsync or direct filesystem access.

## 5. Capture Workflows

### 5.1 Preview workflow

```text
Open Control page
  -> Camera = Detected
  -> Start Preview
  -> wait for LIVE image
  -> compose/focus/orient
  -> capture or stop preview
```

1. Stabilize the camera and remove any lens cap.
2. Check Camera Model, State, Resolution, and Capture path.
3. Select **Start Preview**.
4. Adjust focus and composition.
5. If needed, apply Image or Orientation settings and verify the refreshed image.
6. Leave Preview active for capture continuity or stop it to reduce load/bandwidth.

If Preview says interrupted, wait briefly for the stream to reconnect. If it remains frozen, use
the troubleshooting procedure in Section 8 before restarting the application.

### 5.2 Still-capture workflow

1. Confirm Storage is Healthy and Camera is Detected.
2. Start Preview and compose. Enable Rule of Thirds if useful; the grid is not embedded in media.
3. Set Exposure Time to `0` for normal auto exposure or a positive value for manual exposure.
   Capture Interval does not limit a still exposure, although it must be at least the exposure for
   a valid time-lapse configuration.
4. Select **Capture Still** once.
5. Wait for the success notification; avoid repeated clicks during a long exposure or while the
   full-resolution frame saves.
6. Confirm Preview returns to normal automatic exposure after a manual still.
7. Open Media Library and verify timestamp, exposure, thumbnail, resolution, and file size.
8. Download the original if it is important, then verify the downloaded JPEG opens correctly.

Each selection creates a dedicated timestamped `still-capture` mission with one
`frame_000001.jpg`. Existing media is never overwritten.

### 5.3 Immediate time-lapse workflow

1. Confirm free storage and stable power/cooling.
2. Choose Image and Orientation settings; take a test still.
3. Set Capture Interval, Exposure Time, Hours, and Minutes.
4. Check Estimated frames and use a test JPEG to estimate total storage.
5. Select the physical Lens focal length only if the astronomy guideline is useful.
6. Select **Start immediately**, then **Save Capture Settings**.
7. Select **Begin Time Lapse**.
8. Monitor initial frames, temperature, power, Remaining Time, and ETA.
9. The browser may be closed; capture continues on the Raspberry Pi.
10. Return later and confirm Completed plus the expected frame count.

To stop early, select **Stop Time Lapse** once. No new exposure starts, but an exposure
or file write already underway is allowed to finish. Wait through **Stopping** and
**Generating Preview** to **Completed Early**. cameraQ retains the saved frames, records
the actual stop/count, and adds the generated MP4 to the Library. If no usable frame was
captured, the mission instead shows **Canceled** with an explicit no-video condition.

### 5.4 Scheduled time-lapse workflow

1. Verify **Appliance clock**, timezone, and UTC offset.
2. Choose **Delay** for elapsed hours and minutes or **Time of Day** for a local clock minute.
   Time of Day uses the next occurrence. A repeated hour uses the first occurrence still ahead.
   If the selected minute is skipped during a clock change, choose another time.
3. Press **Set Capture Configuration**. This saves the choice and leaves the mission unarmed.
4. Verify the saved settings, Today or Tomorrow, and the predicted capture finish on the Pi clock.
5. Select **Begin Timelapse**. Delay starts now. Check the scheduled start, finish and countdown.
6. Keep the Pi powered. The browser can disconnect and rejoin. The Pi runs the mission once.
7. To cancel before capture, select **Cancel Scheduled Mission**. To begin immediately instead,
   select **Now**, set and verify the change, then press **Begin Timelapse**.

### 5.5 Reviewing captured media

For stills, use Media Library. Check the timestamp, exposure, thumbnail, dimensions, and size,
then download the original for critical review.

For time-lapse previews, use the Library player or **Download Preview**. Administrators
can inspect the complete mission:

```text
data/missions/<mission-id>/
├── mission.json
├── images/
│   ├── frame_000001.jpg
│   ├── frame_000002.jpg
│   ├── ...
│   └── preview_1080p.mp4
└── logs/
```

`mission.json` records requested and actual timing, capture settings, camera/image/orientation
settings, frame count, frame-capture completion, preview processing state/path/timestamps,
structured capture failures, recovery attempts/timestamps, last successful frame,
terminal failure code/reason, partial-preview state, status, destination, and errors.

### 5.6 Downloading media

**Individual still:** select **Download Original** in Media Library.

**Timelapse review video:** select **Download Preview** in Media Library.

**Whole mission:** use SFTP or rsync from a trusted administrative machine. Example:

```bash
rsync -av --progress \
  <user>@cameraq.local:<cameraq-checkout>/data/missions/<mission-id>/ \
  ./cameraq-missions/<mission-id>/
```

Substitute the real SSH user and absolute checkout path. In Field Mode, replace `cameraq.local` with
`10.42.0.1` if necessary. Verify copied files before removing anything from the Pi.

### 5.7 Deleting media

Media Library deletion applies only to the selected still JPEG:

1. Download/back up the original.
2. Select **Delete**.
3. Verify the capture timestamp in the confirmation dialog.
4. Confirm only when permanent removal is intended.

There is no browser control for deleting time-lapse frames or whole mission folders. Administrators
must archive and verify those missions before filesystem cleanup. Never delete files from a mission
that is Scheduled, Running, or Stopping.

## 6. Operating in the Field

### 6.1 Recommended startup sequence

1. Install the camera and lens securely; connect the camera ribbon only while powered off.
2. Attach adequate cooling and the selected storage device.
3. Connect the regulated supply, battery bank, or UPS.
4. Power the Raspberry Pi and allow approximately one to two minutes for boot and services.
5. Join `cameraQ` from the laptop/tablet and retain the no-Internet connection.
6. Open `http://10.42.0.1`.
7. Confirm Connected, Camera Detected, acceptable Storage, temperature, and Power status.
8. Start Preview, compose, and make a test still.
9. For a long mission, verify interval, exposure, duration, frame estimate, storage budget, cooling,
   battery runtime, and Raspberry Pi clock before Begin Time Lapse.

### 6.2 Battery and power operation

- Use a supply or battery/UPS designed to sustain the Raspberry Pi model, camera, storage, and
  cooling fan at peak load. A battery's printed capacity alone does not guarantee current delivery.
- Test the complete power system under live preview and full-resolution capture before field use.
- Some USB power banks shut off at low load or interrupt output while charging; test both behaviors.
- cameraQ reports Raspberry Pi undervoltage/throttling flags, not battery charge or runtime.
- Treat **Active warning** as an immediate reason to check the cable, connectors, supply, battery,
  and temperature. A Historical warning can remain visible after the momentary condition clears.
- Use UPS vendor shutdown integration if fitted; cameraQ does not manage UPS state in v0.1.

### 6.3 Temperature and cooling

Temperature depends on ambient conditions, enclosure, cooling, preview, capture cadence, exposure,
and orientation path. On the validated Pi 5:

- an earlier warm validation session began around 77–78 °C;
- a full-resolution time-lapse reached approximately 80.4 °C; and
- software-orientation testing reached 82.0 °C and briefly asserted the soft-temperature-limit flag.

Those values demonstrate behavior, not a desired operating target. Sustained temperatures near or
above 80 °C, an Active warning, falling performance, or frequency limiting indicate that cooling or
airflow should be improved. The current reference node has also operated around 69 °C during normal
preview with clean power/throttle flags.

90° and 270° rotations use a software path on the validated camera and can add CPU/memory load.
Stop Preview when it is not needed during a long capture, especially in a hot enclosure.

### 6.4 Storage planning

- The default mission root is `data/missions` in the checkout.
- Full-resolution JPEG quality 100 can consume substantial space; size varies with scene detail.
- Capture one representative still, note its File size, multiply by Estimated frames, and add
  margin for metadata, variation, and operating-system needs.
- The default low-space warning begins below 1 GiB free, but cameraQ does not preallocate a mission
  or guarantee completion when the warning is clear.
- Archive completed missions regularly. A full filesystem can fail captures and disrupt other
  services.
- Time-lapse missions retain completed frames after an early stop, cancellation, or failure.

### 6.5 Shutdown procedure

There is no web power-off control. Use SSH or a local console:

```bash
sudo systemctl poweroff
```

Before shutdown:

1. Cancel a Scheduled mission or stop a Running mission and wait for its terminal state.
2. Verify critical media has finished writing.
3. Issue the poweroff command.
4. Wait for shutdown/activity indications to stop before removing power.

Abrupt power loss can corrupt the filesystem. A running time-lapse is not resumable; after restart
it is marked Failed, although frames already committed normally remain.

## 7. Administration

### 7.1 SSH access

Use the operating-system account provisioned by the administrator; cameraQ does not create an SSH
user.

```bash
# Development or Field with mDNS
ssh <user>@cameraq.local

# Field numeric fallback
ssh <user>@10.42.0.1

# Development numeric fallback
ssh <user>@<development-ip>
```

Use SSH keys where practical. Web access has no login, but SSH retains normal Linux authentication
and `sudo` policy.

### 7.2 `cameraq-mode` commands

```bash
cameraq-mode status
sudo cameraq-mode verify
cameraq-mode dev --dry-run
cameraq-mode field --dry-run
sudo cameraq-mode dev
sudo cameraq-mode field
```

| Command | Effect |
|---|---|
| `status` | Read-only mode, profile, address, route, Internet, service, DHCP, and URL summary |
| `verify` | Read-only PASS/WARN/FAIL preflight of configuration, profiles, units, services, listeners, and state |
| `dev --dry-run` | Checks prerequisites and Development readiness without changing networking |
| `field --dry-run` | Checks prerequisites and Field readiness without changing networking |
| `dev` | Safely selects Development with automatic Field rollback |
| `field` | Safely selects Field with rollback to the previous verified mode when possible |

Run the mutating commands with `sudo`. A warning that an inactive target cannot be proven live is
normal in a targeted dry run; a FAIL is not.

### 7.3 Service commands

Check state:

```bash
sudo systemctl status cameraq nginx avahi-daemon cameraq-dhcp --no-pager
sudo systemctl status cameraq-network-boot.service --no-pager
```

Restart the application only:

```bash
sudo systemctl restart cameraq.service
```

Restarting cameraQ interrupts a running time-lapse and causes it to be marked Failed. A future
scheduled mission is restored after restart. Check `/api/timelapse/status` before maintenance.

Nginx and configuration checks:

```bash
sudo nginx -t
sudo dnsmasq --test --conf-file=/etc/cameraq/dnsmasq-hotspot.conf
```

### 7.4 Viewing logs

```bash
# Application service
sudo journalctl -u cameraq.service -b --no-pager
sudo journalctl -u cameraq.service -f

# Network-mode transitions and rollback
sudo journalctl -u 'cameraq-network-*' -b --no-pager
sudo journalctl -t cameraq-network-mode -b --no-pager
sudo tail -n 200 /var/log/cameraq-network-mode.log

# Supporting services
sudo journalctl -u NetworkManager -u nginx -u avahi-daemon -u cameraq-dhcp -b --no-pager

# Persistent cameraQ application log
tail -n 200 logs/cameraq.log
```

The browser's **Clear View** does not delete the persistent log or journal.

### 7.5 Application configuration

Normal image, orientation, and time-lapse settings should be changed through the web interface.
They are persisted atomically in:

```text
config/cameraq.json
```

Administrator-only settings include the backend, storage path, preview size/frame rate, output
planning frame rate, and low-storage warning threshold. Stop the service before a manual edit,
preserve valid JSON, back up the file, then restart and inspect the journal. Prefer tested web/API
paths when available.

Network-mode configuration is separate:

```text
/etc/cameraq/network-mode.conf
```

It contains profile names, interface, subnet, validation endpoints, service names, and timeouts. It
must not contain Wi-Fi passwords.

### 7.6 Changing the Field hotspot credential

Perform this from Development Mode so a Field credential mistake does not lock out the node:

```bash
sudo ./scripts/provision-standalone-ap.sh --skip-packages \
  --password '<new-8-to-63-character-password>'
sudo cameraq-mode dev
sudo cameraq-mode verify
```

The provisioner updates the existing `cameraQ-Hotspot` profile without activating it. Test the new
credential with a managed Development-to-Field transition, then return to the desired final mode.
Do not put the password in `network-mode.conf`, service units, or documentation committed to Git.

### 7.7 Software and repository updates

Perform updates in Development Mode with no active capture.

1. Check current state and make backups:

   ```bash
   cameraq-mode status
   curl --fail http://127.0.0.1:8080/api/timelapse/status
   git status --short
   ```

2. Preserve `config/cameraq.json`, mission data, and any intentional local changes. Web configuration
   changes can make `config/cameraq.json` appear modified. Do not erase it with `git reset` or
   `git checkout`; reconcile it deliberately.
3. Update with the repository's approved Git workflow. On a clean branch this is typically:

   ```bash
   git pull --ff-only
   ```

4. Install any newly documented Debian dependencies.
5. Run validation:

   ```bash
   PYTHONPATH=src python3 -m pytest -q
   ./deploy/verify-network-mode.sh --source-only
   ```

6. Restart cameraQ and verify:

   ```bash
   sudo systemctl restart cameraq.service
   sudo cameraq-mode verify
   curl --fail http://127.0.0.1:8080/api/status
   ```

7. If service, hotspot, or network-mode deployment assets changed, rerun their documented
   installers in order and repeat the acceptance tests. The service runs directly from the checkout,
   so source changes do not take effect until restart.

## 8. Troubleshooting

Begin with the least disruptive checks. Do not restart cameraQ during a running time-lapse unless
losing that mission is acceptable. Do not stop a network rollback timer merely because SSH dropped.

### 8.1 Quick symptom table

| Symptom | Likely causes | First actions |
|---|---|---|
| Cannot reach cameraQ | Wrong Wi-Fi, mDNS failure, mode transition, Nginx/cameraQ stopped | Confirm connected SSID; try numeric IP; run `cameraq-mode status`; check services |
| Preview frozen | Stream reconnecting, weak Wi-Fi, high load/temperature, camera/backend fault | Wait briefly; Stop/Start Preview; inspect Camera and Log; check system load |
| No hotspot | Node is in Development, Field transition failed, AP/profile/radio problem | Wait for rollback; check `cameraq-mode status`; run Field dry run; inspect network log |
| Cannot return to Development | `SpatialQ` unavailable, bad credentials, no DHCP/route, DNS/HTTPS validation failure | Remain on returned Field hotspot; inspect transition reason and NetworkManager; repair existing profile |
| No storage / Low space | Full filesystem, unavailable path, permissions, detached storage | Stop new capture; inspect Storage; archive files; verify path and mount; check journal |
| Camera unavailable | Ribbon/camera/power issue, another process owns camera, permissions/backend failure | Stop competing camera apps; inspect camera journal; list cameras; power down before cable work |
| Slow preview | Weak Wi-Fi, multiple viewers, CPU load, 90°/270° software rotation, thermal limiting | Move closer, close extra viewers, stop preview during capture, check temperature/power |
| Time-lapse will not start | Invalid duration/interval/exposure, invalid start choice, camera/storage fault, another active job | Read inline validation, check Appliance clock, Camera, Storage, and mission state |
| Power shows Historical warning | Undervoltage/throttle/temperature condition occurred since boot | Inspect power/cooling; historical state can remain after the cause clears |

### 8.2 Cannot reach cameraQ

1. Confirm the laptop/tablet is on `SpatialQ` for Development or `cameraQ` for Field.
2. In Field, try `http://10.42.0.1`; in Development, find the DHCP address from the router or
   `cameraq-mode status`.
3. From SSH/console:

   ```bash
   cameraq-mode status
   sudo systemctl status cameraq nginx avahi-daemon --no-pager
   curl --fail http://127.0.0.1:8080/api/status
   curl --fail http://127.0.0.1/
   ```

4. If loopback works but `cameraq.local` does not, diagnose Avahi/client mDNS and use the numeric IP.
5. If port 8080 fails, inspect `journalctl -u cameraq`. If 8080 works but port 80 fails, inspect
   Nginx and run `sudo nginx -t`.

### 8.3 Preview frozen or slow

1. Check whether the Camera panel still says Detected and Preview Active.
2. Wait several seconds for automatic stream reconnection.
3. Select Stop Preview, then Start Preview.
4. Close extra browser tabs/viewers and move closer to the Field hotspot.
5. Check CPU temperature, CPU, Memory, and Power. Temporarily restore 0°/180° orientation if testing
   whether software rotation is the load source.
6. Inspect application logs. If another process owns the camera, stop it.
7. Restart `cameraq.service` only when no capture is running.

### 8.4 No hotspot or client gets no address

From console or a surviving Development/Ethernet connection:

```bash
cameraq-mode field --dry-run
sudo cameraq-mode field
nmcli -g GENERAL.CONNECTION,IP4.ADDRESS device show wlan0
iw dev wlan0 info
sudo systemctl status cameraq-dhcp.service --no-pager
sudo ss -lun 'sport = :67'
sudo cat /var/lib/misc/cameraq-dnsmasq.leases
```

Field requires `cameraQ-Hotspot`, `type AP`, `10.42.0.1/24`, active DHCP, and UDP port 67. Check the
regulatory country/channel and NetworkManager journal if the radio cannot enter AP mode.

### 8.5 Cannot return to Development

`cameraq-mode dev` intentionally rolls back to Field when Development is not usable. From the
restored hotspot:

```bash
cameraq-mode status
cameraq-mode dev --dry-run
nmcli connection show SpatialQ
sudo tail -n 100 /var/log/cameraq-network-mode.log
sudo journalctl -u NetworkManager -b --no-pager
```

Verify `SpatialQ` is in range, credentials are correct, DHCP supplies an address, a default route
exists, NetworkManager reports full connectivity, DNS works, and the configured HTTPS endpoints
are reachable. Repair the existing profile; do not create duplicate profiles with similar names.

### 8.6 No storage or capture fails

```bash
curl --fail http://127.0.0.1:8080/api/storage/status
df -h
ls -ld data data/missions
sudo journalctl -u cameraq.service -b --no-pager
```

Check free space, mount availability, and write permission for the non-root account running
`cameraq.service`. Archive completed missions before deleting. If the configured storage is an
external device, ensure it is mounted at the expected path before cameraQ starts.

### 8.7 Camera unavailable

1. Close Thonny, `rpicam-*`, libcamera, and other applications that may own the camera pipeline.
2. Check:

   ```bash
   sudo journalctl -u cameraq.service -b --no-pager
   rpicam-hello --list-cameras
   sudo fuser -v /dev/media0 /dev/media2 /dev/video0
   ```

3. If no camera is detected, shut the Pi down before reseating the camera ribbon or changing
   hardware.
4. Restart cameraQ after resolving contention:

   ```bash
   sudo systemctl restart cameraq.service
   ```

Real-backend failure remains visible; cameraQ does not silently switch to the mock backend.

### 8.8 Network recovery when neither mode is reachable

Use a local console. First inspect active transition/rollback units and logs. Allow an armed rollback
to finish. If manual Field recovery is required:

```bash
sudo nmcli connection down SpatialQ
sudo nmcli connection modify SpatialQ connection.autoconnect no
sudo nmcli connection modify cameraQ-Hotspot connection.autoconnect yes
sudo nmcli connection up cameraQ-Hotspot ifname wlan0
sudo systemctl start cameraq-dhcp.service
sudo cameraq-mode field
```

The final `cameraq-mode field` records reboot persistence consistently. For stale state, manual
Development recovery, component repair, backups, and uninstall, follow
[NETWORK_RECOVERY.md](NETWORK_RECOVERY.md).

## 9. Acceptance Testing

The reference-node checklist completed successfully on 2026-07-21. The installed verifier reported
19 PASS, 0 WARN, and 0 FAIL in Development Mode. Repeat the assisted tests after commissioning a
new node or changing networking, service, camera, storage, or power behavior.

### 9.1 Development to Field

| Step | Expected success |
|---|---|
| Start on `SpatialQ`; run `cameraq-mode status` | Development, usable DHCP address, Internet yes, core services active |
| Run `cameraq-mode field --dry-run` | No FAIL; inactive-Field warning is acceptable |
| Run `sudo cameraq-mode field` | SSH disconnects; transition continues |
| Join `cameraQ` from a separate laptop/tablet | Client receives `10.42.0.x`; no-Internet warning is expected |
| Open both Field URLs | `cameraq.local` and `10.42.0.1` load cameraQ |
| Test SSH, Preview, Still, Timelapse | All function; still appears in Library; time-lapse reaches expected count |

### 9.2 Field to Development

| Step | Expected success |
|---|---|
| Start connected to `cameraQ`; run status | Field, `10.42.0.1/24`, DHCP active |
| Run `cameraq-mode dev --dry-run` | No FAIL; inactive-Development warning is acceptable |
| Run `sudo cameraq-mode dev` | SSH disconnects; Field SSID may disappear |
| Join `SpatialQ` and reconnect | `cameraq.local` or DHCP address answers |
| Validate normal services | DNS, Internet, SSH, cameraQ, package/Git/Codex access work; DHCP service is inactive as expected |

### 9.3 Automatic rollback

Do not corrupt the real `SpatialQ` profile. Administrators should create a temporary, deliberately
unreachable profile while the node is in verified Field Mode:

```bash
sudo nmcli connection add type wifi ifname wlan0 \
  con-name cameraQ-Rollback-Test ssid cameraQ-intentionally-unavailable
sudo nmcli connection modify cameraQ-Rollback-Test connection.autoconnect no
```

Temporarily set `DEV_CONNECTION=cameraQ-Rollback-Test` in
`/etc/cameraq/network-mode.conf`, run the Development dry run, then request Development. Success
means:

1. Field disappears while Development is attempted;
2. the request fails within the configured timeout;
3. `cameraQ` returns automatically;
4. Field DHCP, HTTP, and SSH work again; and
5. logs record failed Development validation and successful Field rollback.

Restore `DEV_CONNECTION=SpatialQ`, delete only the temporary test profile, and verify:

```bash
sudo nmcli connection delete cameraQ-Rollback-Test
sudo cameraq-mode verify
```

The CLI's “rolled back” result/exit code 5 is success for this deliberate failure test.

### 9.4 Persistence

Test both modes:

1. Select Development, reboot, reconnect on `SpatialQ`, and confirm Development, Internet, SSH,
   cameraQ, and inactive hotspot DHCP.
2. Select Field, reboot, reconnect to `cameraQ`, and confirm `10.42.0.1`, DHCP, both browser URLs,
   SSH, and intentional lack of Internet.
3. Select the desired final mode explicitly after testing.

Optional degraded-boot test: save Development, make `SpatialQ` unavailable, and reboot. The node
should start Field for recovery while retaining `dev` as the preferred mode for a future boot.

## 10. FAQ

### Does Field Mode require a router or Internet connection?

No. The Raspberry Pi is the access point and all camera operation is local. A no-Internet warning is
expected.

### Why does my tablet leave the cameraQ Wi-Fi?

Some devices prefer cellular or a known Wi-Fi network when `cameraQ` has no Internet. Choose to stay
connected, temporarily disable automatic switching, and reopen `http://10.42.0.1`.

### Can Preview stay active during capture?

Yes. The validated IMX477 dual-stream path supports preview during still and time-lapse capture.
Stopping Preview can reduce bandwidth, CPU use, and temperature.

### Does the Rule of Thirds grid appear in saved images?

No. It is a low-overhead browser layer positioned over the displayed preview image. It scales with
landscape or portrait preview bounds and never enters the camera stream, still capture, or
time-lapse pipeline.

### How do I use manual exposure for a still?

Enter a positive number of seconds in Exposure Time and select Capture Still. Use `0` for normal
automatic exposure. The displayed value is used immediately, and automatic exposure is restored
afterward so Preview returns to normal.

### Is the preview the same quality as the saved JPEG?

No. Preview is normally 1280 × 720 at 10 fps. Saved captures use the configured image resolution
and JPEG quality, normally 4056 × 3040 at quality 100 on the reference node.

### Does cameraQ create a time-lapse video?

Yes. After successful frame capture it uses ffmpeg to create a fixed 30 fps,
1920 × 1080 H.264/yuv420p `preview_1080p.mp4`. The full 4:3 camera frame is scaled and
padded. **Download Preview** saves the review MP4. The [Media Library](media-library.md)
also offers **Download 4K** for verified files from earlier missions.

### Why are time-lapse frames missing from Media Library?

The Library shows the generated video, not hundreds or thousands of individual source
frames. Retrieve a complete time-lapse mission with SSH/SFTP/rsync or direct storage
access.

### What if preview encoding fails or is interrupted?

cameraQ keeps the mission **Completed** as a successful frame capture and shows a preview
warning. All JPEG frames remain available. The error is stored in `mission.json` and the
application log. Interrupted encoding is not automatically retried after restart, and a
valid already-finished MP4 is never overwritten unnecessarily.

A failed capture mission is different: it remains **Failed** even when its partial
preview succeeds. Partial preview generation resumes after an application restart and
the Library labels the artifact **Partial Video**.

### Can I close the browser during a capture?

Yes. Capture runs on the Raspberry Pi. A scheduled or running mission is not a browser timer. Keep
the Pi powered.

### Does a time-lapse resume after power loss or service restart?

A future Scheduled mission is restored. A mission that was already Running is marked Failed after
restart and does not resume; completed frames remain.

### Can two people use cameraQ at once?

Multiple browsers can observe the same state, but controls are global. Coordinate actions: one user
can stop Preview, change settings, cancel a mission, or delete a still for everyone.

### What does Power: Historical warning mean?

The Raspberry Pi recorded an undervoltage, throttling, frequency-cap, or soft-temperature event
since boot. The immediate condition may have cleared. Check power and cooling rather than assuming
the flag is harmless.

### Why is Capture Still disabled?

The camera is unavailable, a time-lapse is Scheduled/Running/Stopping, or a capture request is
already pending.

### Why are settings controls disabled?

Image, Orientation, Mission, and Capture Settings are locked while a time-lapse is active to prevent
mid-mission changes.

### Can cameraQ be exposed to the public Internet?

Not safely in its current form. It has no application authentication or HTTPS and uses a local
Flask server behind Nginx. Keep it on trusted/private networks.

### How do I safely turn it off?

Stop/cancel active capture, wait for terminal state, SSH to the Pi, run
`sudo systemctl poweroff`, and wait for shutdown before removing power.

## 11. Appendix

### 11.1 Command reference

| Task | Command |
|---|---|
| Network summary | `cameraq-mode status` |
| Full network preflight | `sudo cameraq-mode verify` |
| Development dry run | `cameraq-mode dev --dry-run` |
| Field dry run | `cameraq-mode field --dry-run` |
| Select Development | `sudo cameraq-mode dev` |
| Select Field | `sudo cameraq-mode field` |
| Application status | `sudo systemctl status cameraq.service --no-pager` |
| Restart application | `sudo systemctl restart cameraq.service` |
| Follow application journal | `sudo journalctl -u cameraq.service -f` |
| Network-mode log | `sudo tail -n 200 /var/log/cameraq-network-mode.log` |
| Check Nginx | `sudo nginx -t` |
| Check hotspot DHCP config | `sudo dnsmasq --test --conf-file=/etc/cameraq/dnsmasq-hotspot.conf` |
| Check listening web ports | `ss -ltn 'sport = :80 or sport = :8080'` |
| List cameras | `rpicam-hello --list-cameras` |
| Check preview encoder | `ffmpeg -version` |
| Run tests | `PYTHONPATH=src python3 -m pytest -q` |
| Shut down Pi | `sudo systemctl poweroff` |

### 11.2 Repository directory layout

| Path | Purpose |
|---|---|
| `config/cameraq.json` | Persistent application settings |
| `data/missions/` | Mission directories, metadata, and JPEGs |
| `logs/cameraq.log` | Persistent application log |
| `src/cameraq/` | Application source |
| `src/cameraq/templates/` | Control and Media Library pages |
| `src/cameraq/static/` | Browser JavaScript and CSS |
| `scripts/` | Application service and Field foundation installers/helpers |
| `deploy/` | systemd templates, network-mode utility/config, Nginx/DHCP/Avahi assets |
| `systemd/` | Network transition, rollback, and boot-restoration units |
| `docs/` | Operational, recovery, architecture, API, and validation documentation |
| `tests/` | Automated mock-backend and deployment tests |

### 11.3 Installed configuration and state

| Path | Purpose |
|---|---|
| `/etc/systemd/system/cameraq.service` | cameraQ application service |
| `/etc/cameraq/network-mode.conf` | Dual-mode settings |
| `/etc/cameraq/dnsmasq-hotspot.conf` | Field DHCP settings |
| `/etc/nginx/sites-available/cameraq` | Port-80 reverse proxy |
| `/etc/avahi/services/cameraq-http.service` | HTTP service advertisement |
| `/etc/NetworkManager/dispatcher.d/90-cameraq-dhcp` | Field DHCP start/stop hook |
| `/var/lib/cameraq-network-mode/desired-mode` | Persistent selected mode |
| `/run/cameraq-network-mode/` | Ephemeral transition/result state |
| `/var/backups/cameraq-network-mode/` | Network-mode installer backups |
| `/var/backups/cameraq-standalone-ap/` | Field provisioner backups |

### 11.4 Service names

| Service/unit | Purpose | Expected normal state |
|---|---|---|
| `cameraq.service` | Camera application on port 8080 | Enabled and active |
| `nginx.service` | HTTP entry point on port 80 | Enabled and active |
| `avahi-daemon.service` | `cameraq.local` mDNS | Enabled and active |
| `NetworkManager.service` | Owns network profiles and `wlan0` | Enabled and active |
| `cameraq-dhcp.service` | DHCP for Field clients | Active only in Field |
| `cameraq-network-transition@.service` | Development/Field transition | Inactive except during switch |
| `cameraq-network-rollback.service` | Automatic rollback | Inactive except during rollback |
| `cameraq-network-boot.service` | Restores selected mode at boot | Enabled; oneshot/inactive after completion |

### 11.5 Network summary

| Property | Development | Field |
|---|---|---|
| NetworkManager profile | `SpatialQ` | `cameraQ-Hotspot` |
| SSID | Site network, normally `SpatialQ` | `cameraQ` |
| Pi address | DHCP | `10.42.0.1/24` |
| Client addressing | Site DHCP | Pi DHCP, `10.42.0.10-250` |
| Default route | Required on `wlan0` | None on Field Wi-Fi |
| Internet | Required/validated | Intentionally unavailable |
| Browser | `cameraq.local` or DHCP IP | `cameraq.local` or `10.42.0.1` |

### 11.6 Log locations

| Log/state | Location or command |
|---|---|
| Browser-visible application events | Control page Log panel |
| Persistent application log | `logs/cameraq.log` |
| Application service journal | `journalctl -u cameraq.service` |
| Network-mode file log | `/var/log/cameraq-network-mode.log` |
| Network-mode journal | `journalctl -t cameraq-network-mode` |
| Supporting services | `journalctl -u NetworkManager -u nginx -u avahi-daemon -u cameraq-dhcp` |
| Nginx error log | `/var/log/nginx/error.log` |
| DHCP leases | `/var/lib/misc/cameraq-dnsmasq.leases` |
| Per-mission metadata/errors | `data/missions/<mission-id>/mission.json` |

### 11.7 Useful URLs

| URL | Purpose |
|---|---|
| `http://cameraq.local/` | Preferred Control page when mDNS works |
| `http://10.42.0.1/` | Field Control page numeric fallback |
| `http://cameraq.local/library` | Media Library |
| `http://10.42.0.1/library` | Field Media Library numeric fallback |
| `http://127.0.0.1:8080/api/status` | Local administrator application summary |
| `http://127.0.0.1:8080/api/camera/status` | Local camera diagnosis |
| `http://127.0.0.1:8080/api/storage/status` | Local storage diagnosis |
| `http://127.0.0.1:8080/api/system/status` | Local system/power diagnosis |
| `http://127.0.0.1:8080/api/timelapse/status` | Local mission-maintenance check |

### 11.8 Related documentation

- [NETWORK_MODES.md](NETWORK_MODES.md) — dual-mode behavior and detailed assisted tests
- [NETWORK_RECOVERY.md](NETWORK_RECOVERY.md) — console recovery, stale state, repair, and uninstall
- [service-mode.md](service-mode.md) — application systemd lifecycle
- [standalone-access-point.md](standalone-access-point.md) — Field foundation and provisioning
- [hardware-validation.md](hardware-validation.md) — validated camera, thermal, and power observations
- [api-contract.md](api-contract.md) — HTTP API for developers and diagnostics

## Maintaining this guide

Update this guide whenever user-visible controls, workflows, defaults, URLs, network credentials,
service names, file locations, warnings, recovery behavior, or acceptance criteria change. Replace
the screenshot placeholders only with captures of the actual current interface, and update captions
and control tables in the same change.
