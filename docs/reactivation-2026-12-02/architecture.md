# CameraQ architecture

This archived assessment describes the system before Adaptive Exposure V1 was deployed. See the [Maine release notes](../maine-field-release.md) for the later software and test results.

December 2, 2026 · Observed deployment and source at `753e209`

## Software and hardware

```mermaid
flowchart LR
    Browser["Browser · Control, Library, Settings, Help"]
    CLI["Operator CLI · local API, systemd, Git, NetworkManager"]
    Nginx["Nginx · TCP 80"]
    API["Flask / Jinja · Werkzeug TCP 8080"]
    Camera["CameraService + preview state"]
    Capture["CaptureService · scheduling and watchdog"]
    Child["Isolated Picamera2 worker · bounded IPC"]
    Sensor["Sony IMX477 · CSI-2 / RP1 / PiSP"]
    Store["StorageService · mission JSON and JPEGs"]
    Encode["PreviewVideoService · serialized FFmpeg"]
    Metrics["SystemService · psutil, temperature, vcgencmd"]
    Logs["Logging · browser buffer, rotating file, journal"]
    Config["ConfigService · validated JSON"]
    Disk["MMC card · root ext4"]

    Browser <-->|"HTML, JSON, MJPEG, media"| Nginx
    Nginx <-->|"loopback proxy"| API
    CLI <-->|"local requests"| API
    API --> Camera & Capture & Store & Metrics & Logs & Config
    Capture --> Camera & Store & Encode
    Camera <-->|"commands and latest frames"| Child
    Child <-->|"libcamera / V4L2"| Sensor
    Encode --> Store
    Store --> Disk
    Config --> Disk
    Logs --> Disk
```

`cameraq.service` runs one threaded Werkzeug process with the reloader/debugger disabled. It owns the scheduler, persistent config and mission state, with one spawned process owning the real camera. The app and Nginx start at boot. Nginx proxies to loopback and disables request/response buffering for the entire site, with 1 h proxy read/send timeouts. The backend also binds all IPv4 interfaces. The static assets are local. The explicit mock backend uses synthetic imagery and exercises the same application path without Picamera2.

## Capture, storage, processing, and delivery

```mermaid
flowchart TB
    Request["Still or time-lapse requested"]
    Type{"Capture kind"}
    Shed["Backend scheduler · Pi wall clock and stop deadline"]
    Frame["Camera worker · serialized capture"]
    Commit["Save original JPEG and update mission.json"]
    Kind{"Mission and outcome"}
    Stills["Index dedicated still"]
    Queue["Queue natural end, stopped early, or eligible partial"]
    Encode["FFmpeg · 1920 × 1080 · H.264 · 30 fps"]
    Verify["Validate MP4 and record preview status"]
    Media["GET /api/media · typed Library entries"]
    Fetch["JPEG thumbnail / original · MP4 stream / download"]
    Failure["Keep originals and record failure"]
    Request --> Type
    Type -->|"Still"| Frame
    Type -->|"Time-lapse now or scheduled"| Shed --> Frame
    Frame --> Commit --> Kind
    Kind -->|"Still"| Stills --> Media
    Kind -->|"Time-lapse with usable frames"| Queue --> Encode --> Verify
    Verify -->|"Success"| Media --> Fetch
    Verify -->|"Failure"| Failure
    Kind -->|"No usable frames"| Failure
```

- Each job gets a new mission folder under `data/missions`, with `mission.json`, an `images` directory containing numbered JPEGs, and a `logs` directory. Metadata schema v8 retains compatibility fields and save-state details. Config and mission JSON are written with atomic replacement.
- Manual exposure is applied before a frame and normally restored to auto at completion. During a running job the immutable snapshot for each in-flight frame protects it from CLI edits. Slots follow monotonic elapsed time and skip missed periods. Scheduled starts persist and use the appliance wall clock. Graceful stop lets a started capture finish and queues the same encoder once if usable frames exist.
- Source JPEGs stay in place while one FFmpeg job scales and pads the full frame, encodes with `libx264`, `yuv420p`, CRF 20, and fast-start MP4. Output is `images/preview_1080p.mp4`. A new capture can suspend the encoder and resume it when camera work ends. The Library serves media directly from local storage, with conditional/range support for video.
- A camera worker timeout or failure can trigger up to three recoveries. Exhaustion preserves successfully saved frames and can enqueue a partial preview. Restart can restore a saved schedule and find overdue schedules. An interrupted running mission fails in place, retaining its originals. Preview-encode failures have independent status. An interrupted full preview is logged as failed, and eligible interrupted partial previews may requeue.
- All review processing, storage, and Library operations are local. There is no dependency on LaunchQ, the Mac, cloud infrastructure, or an Internet connection. Native-resolution/4K mastering and astrophotography processing remain outside this pipeline.

## Network topology

```mermaid
flowchart LR
    Mac["Mac / lab LAN"]
    Router["Lab router · DHCP"]
    Field["Field phone, tablet, or laptop"]
    Site["Existing Wi-Fi · saved client profiles"]
    subgraph Pi["CameraQ Raspberry Pi"]
        Eth["eth0 · DHCP IPv4 lease"]
        AP["wlan0 AP · cameraQ · 10.42.0.1/24"]
        STA["wlan0 client · site DHCP"]
        DHCP["dnsmasq DHCP only · 10.42.0.10–250"]
        Avahi["Avahi · cameraq.local"]
        Web["Nginx 80 → Flask 8080"]
        SSH["SSH 22"]
        Switch["NetworkManager + systemd mode controller"]
    end
    Mac <-->|"Ethernet LAN"| Eth
    Router -->|"IP / default route"| Eth
    Field <-->|"WPA2, 2.4 GHz channel 6"| AP
    DHCP --> AP
    Site <-->|"Wi-Fi infrastructure"| STA
    Switch -.->|"one wlan0 role at a time"| AP
    Switch -.-> STA
    Eth --> Web & SSH & Avahi
    AP --> Web & SSH & Avahi
    STA --> Web & SSH & Avahi
```

| Scenario | Assignment and implemented state | Web access | SSH access | Internet and fallback |
| --- | --- | --- | --- | --- |
| Standalone Field | Active `cameraQ-Hotspot`, SSID `cameraQ`. Static Pi `10.42.0.1/24`; client DHCP `.10–.250`, 12 h lease. AP mode, DHCP socket, client lease and HTTP at the AP address were observed. | `http://10.42.0.1`; `http://cameraq.local` where local mDNS resolves correctly. | `ssh USER@10.42.0.1`; mDNS is an alternative. Lab login verified. Field SSH is supported by the all-interface listener and needs a client check. | AP profile sets no upstream route on `wlan0`; DHCP advertises the Pi as router and suppresses DNS. Appliance features are local. |
| Wi-Fi client / Development | Infrastructure profiles are present. The mode controller selects the configured Development profile. A second saved site profile uses DHCP and autoconnect. It appeared in the boot validation error. Rotated July logs record successful Development profile restores. No controlled Development pass was performed in December. | `http://cameraq.local` or the client-network lease where that LAN permits peer access. | `ssh USER@cameraq.local` or discovered lease. | A valid Development transition requires a usable IPv4 lease, a `wlan0` default route, NetworkManager full connectivity, and DNS/HTTPS probes for GitHub and Debian. Failure attempts rollback to Field. |
| Wired lab | `netplan-eth0` DHCP and autoconnect. An IPv4 lease and default route through the lab router were observed; IPv6 also present. Ethernet and the hotspot were simultaneously active. | HTTP via the Ethernet lease was verified from the Mac. `cameraq.local` resolved to that address. | SSH to the Ethernet lease was verified with the known host key and operator authentication. | Ethernet has its own default route. It provides a recovery path when the lab DHCP network is available. The networking controller changes `wlan0`. |

NetworkManager owns profile activation. Its dispatcher starts and stops the AP-only DHCP unit. Avahi advertises mDNS. The controller creates a systemd transition job and transient rollback timer, locks the operation, validates the resulting mode, and writes the successful desired mode under `/var/lib/cameraq-network-mode`. It adjusts autoconnect for the two configured profiles, leaving other saved profiles able to compete. Saved Development mode on this boot first met a different auto-starting profile, then fell back to Field. Field's Nginx check failed at 11:01:10, the same second Nginx reached active. Source ordering places the boot-mode unit before `network-online.target` while Nginx wants and starts after that target. This explains the likely startup dependency interaction. Rotated July logs show another Field fallback failing on the same Nginx check. Verify the result on an authorized cold boot before depending on headless recovery.

## HTTP interface

All API paths below are under `/api`. JSON success uses `ok` and `data`; API errors use `ok`, `error.code`, and `error.message`. The media and preview responses carry their native content types. Source coverage includes routes whose write behavior was left untouched during this assessment.

| Method and path | Behavior |
| --- | --- |
| GET `/`, `/library`, `/settings`, `/help` outside API | Templates and local assets. |
| GET `/status`, `/camera/status`, `/system/status`, `/storage/status` | Version, camera and worker, power/load, and storage telemetry. A successful HTTP response can still carry warnings. |
| POST `/camera/preview/start`, `/camera/preview/stop`; GET `/camera/preview/stream` | Control the preview pipeline and stream multipart MJPEG while available. |
| POST `/camera/capture` | New still mission, optional JSON `mission_name` and `exposure_time_seconds`. |
| GET `/missions/active`; POST `/missions` | Fetch active metadata or create a named draft using JSON `name`. |
| GET `/config`; PUT `/config/image`, `/config/orientation`, `/config/timelapse` | Read config or update dimensions/format/quality, rotation/mirrors, and capture defaults. Time-lapse compatibility fields include seconds and frame count alongside hours/minutes. |
| POST `/timelapse/start` | Accepts optional mission name, interval, duration hours/minutes or compatibility seconds/frame count, exposure seconds, and Pi-local `scheduled_start_at`. |
| GET `/timelapse/status`; POST `/timelapse/stop` | Job state and progress, scheduled cancel or active graceful stop. |
| GET/PUT `/timelapse/exposure` | Query or send JSON `exposure_time_seconds`. Zero = auto. API requires a running mission for changes. |
| GET `/captures`, `/media` | Legacy still listing and the current typed still/video Library. |
| GET `/captures/<mission_id>/<filename>/thumbnail` or `/download`; DELETE `/captures/<mission_id>/<filename>` | Derived JPEG thumbnail, original attachment, or authorized operator deletion. The app supplies no authentication. |
| GET `/videos/<mission_id>/<filename>` or `/download` | Native preview stream, or original review MP4 as attachment. |
| GET `/logs?limit=N`; POST `/logs/clear-view` | Most recent in-process log entries, default 200 and range 1–1000, or clear the in-process view. |

The four pages, their assets, all primary status routes, media index, thumbnail/attachments and MP4 range response were verified in operation. Sources of truth for the full route map are `src/cameraq/app.py` and `src/cameraq/api/routes.py`. No dedicated readiness or version-by-commit HTTP endpoint currently exists. See the [deployment baseline](baseline.md).
