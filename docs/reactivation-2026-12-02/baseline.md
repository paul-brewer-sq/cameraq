# CameraQ deployment baseline

This archived assessment describes the system before Adaptive Exposure V1 was deployed. See the [Maine release notes](../maine-field-release.md) for the later software and test results.

Observed on December 2, 2026, approximately 11:08–11:25 EST. Application status, live HTTP assets, Pi shell, and GitHub refs were checked independently. Measurements below describe the sampled boot.

## Repository identity

| Item | Observed value |
| --- | --- |
| Active Pi checkout | `~/cameraq`, single worktree |
| Checked-out branch | `feature/bootstrap-v0.1`, tracks `origin/feature/bootstrap-v0.1` |
| Running source baseline | `753e209fdf433a6552ec95d4d82336772c70b3e6` plus the working-tree configuration below. The service uses this checkout and the public CLI identified `753e209`. The three HTTP-served JavaScript assets matched the checkout by SHA-256. |
| Local and GitHub `main` | `bfd29d2e57a576159ad2bd0fe60393a3f9084dc5` |
| Origin | `git@github.com:paul-brewer-sq/cameraq.git`. Both public GitHub branch refs matched the Pi's local and tracking refs. Six reachable commits, two branches, no tags or stashes seen. No GitHub issues or pull requests returned by the project searches. [GitHub source](https://github.com/paul-brewer-sq/cameraq) |
| Tracked local edit | `config/cameraq.json`. The active defaults are **1 s interval, 10 min duration**, 600 estimated frames, 599 s nominal span, 60 s planning video at 10 fps. Committed defaults were **15 s, 10 h**, 2,400 frames and a 240 s planning video at 10 fps. The encoder uses 30 fps. |
| Untracked | `package-lock.json`, 86 bytes. No `package.json` or frontend build requirement in the baseline. No staged changes. Runtime mission data, caches, and log are ignored as applicable. |
| Mac | The Mac assessment directory was an initial Git workspace with an unborn `main`, no application files, and no remote. A separate non-Git archive on the Mac holds the bootstrap bundle, UI PNG and a July MP4. |
| Preservation | The public origin already retains all six commits. The Pi and origin refs were read without fetch, checkout, commit, tag, or push. A tracked source snapshot was streamed to a Mac temp directory for assessment. The installed configuration, ignored mission media, and Codex records remain separate from Git history. |

The Pi and Mac copies of `cameraq_markdown_bundle.zip` matched SHA-256 `ac0d37dd1deb52e74cbffd87d5e0f5220161297cbe9846cd36ef18c33c3072b7`.

## Installed runtimes

| Component | Version or interface |
| --- | --- |
| Board and OS | Raspberry Pi 5 Model B Rev 1.0, 7.9 GiB usable RAM, aarch64. Debian GNU/Linux 13.5 (trixie) with Raspberry Pi reference image dated June 18, 2026. |
| Kernel | `6.18.34+rpt-rpi-2712`, Debian build `1:6.18.34-1+rpt1` |
| Application | `0.1.0`, Python 3.13.5, Flask 3.1.1, Pillow 11.1.0, psutil 7.0.0 |
| Camera | Picamera2 0.3.36, libcamera `0.7.1+rpt20260609`, rpicam-apps 1.12.0. The camera-tool build banner contains a date string later than the assessment date, so package version and actual boot clock are the baseline. |
| Encoding and tooling | FFmpeg `7.1.5-0+deb13u1+rpt1`, Git 2.47.3, pytest 8.3.5, Node v22.23.1, Codex CLI 0.144.6, tmux 3.5a |
| Network | Nginx 1.26.3, NetworkManager 1.52.1, dnsmasq 2.91, Avahi 0.8, OpenSSH server 10.0p1, iw 6.9 |
| Clock | `America/New_York`, EST UTC−05:00 at inspection. NTP synchronized and `/dev/rtc0` present. RTC backup battery and cold offline clock retention are unverified. |
| Workstation | Apple silicon Mac, macOS 26.7.1 at inspection. Node and FFprobe available. Default Mac Python lacked the CameraQ dependencies and pytest. |

## Services and files

| Item | Runtime state and location |
| --- | --- |
| Application | `cameraq.service` active/enabled, the deployment user and group, working directory `~/cameraq`. Installed unit `/etc/systemd/system/cameraq.service` renders the checkout's placeholders. Runs `run-cameraq.sh --host 0.0.0.0 --port 8080`. No drop-ins or automatic restarts recorded. Restart always, 5 s delay, startup burst 5 per 60 s, SIGTERM and 30 s stop limit. |
| Reverse proxy | `nginx.service` active/enabled. `/etc/nginx/sites-enabled/cameraq` links to `/etc/nginx/sites-available/cameraq`, which matches `deploy/standalone-ap/cameraq.nginx.conf`. Socket 80 on IPv4 and IPv6, IPv4 backend `127.0.0.1:8080`. |
| Network | `NetworkManager.service`, `avahi-daemon.service`, and `ssh.service` active/enabled. Ethernet `netplan-eth0` and Wi-Fi `cameraQ-Hotspot` active together. SSH listens on port 22. Netplan definitions under `/etc/netplan`, saved NetworkManager profiles under `/etc/NetworkManager/system-connections`. |
| Hotspot DHCP | `cameraq-dhcp.service` active/static, installed under `/etc/systemd/system`. Dispatcher `/etc/NetworkManager/dispatcher.d/90-cameraq-dhcp` toggles it with the AP. `/etc/cameraq/dnsmasq-hotspot.conf`, leases `/var/lib/misc/cameraq-dnsmasq.leases`. |
| Mode lifecycle | `cameraq-network-boot.service` **failed/enabled**, exit 6. `cameraq-network-transition@.service` and `cameraq-network-rollback.service` static. No transition, stale state, or armed rollback was reported. `/etc/cameraq/network-mode.conf` selects the Development profile, `cameraQ-Hotspot`, 60 s Development validation and 45 s Field validation. Persisted `/var/lib/cameraq-network-mode/desired-mode` contains `dev`. Transient state belongs under `/run/cameraq-network-mode`. |
| Operator executables | `/usr/local/bin/cameraq` matches the source launcher after checkout-path substitution. `/usr/local/sbin/cameraq-mode` matched the tracked script byte-for-byte. `cameraq-dev` and `cameraq-field` are installed symlinks in the same directory. Legacy `cameraq-hotspot-rollback` is installed there too. |
| Runtime settings | `~/cameraq/config/cameraq.json`. Real backend, 4056 × 3040 JPEG quality 100, rotation 0 and both mirrors off, 1280 × 720 preview configured at 10 fps, auto exposure, 1 GiB low-space warning, maximum three camera recovery attempts. |
| Data and logs | `~/cameraq/data/missions` on root ext4 and `~/cameraq/logs/cameraq.log`. Service output in the journal. Network log `/var/log/cameraq-network-mode.log`, weekly rotation, eight kept per policy. Application file rotation uses 5 MiB per file with three backups. |
| HTTP routes | The Ethernet lease answered HTTP 200 on both ports 80 and 8080 from the Mac. `http://10.42.0.1/` returned 200 from the Pi. The Mac independently resolved `cameraq.local` to the Pi’s Ethernet address on the lab LAN. |

## Baseline checks

- Verified API readings for application, camera, configuration, system, storage, timelapse, media, and recent log. The listed GETs returned HTTP 200. The older still list and active-mission lookup also returned 200. The live-exposure query correctly returned 409 while idle.
- Verified a full-resolution JPEG attachment and thumbnail, an MP4 HTTP byte range (206), and two existing MP4 attachments (200, H.264, 1920 × 1080, 30 fps). One was partial and the other was a completed two-frame time-lapse that decoded cleanly.
- On the Pi, the read-only CLI status handler reported healthy and idle, and the exposure query reported no active mission. Network verify yielded 18 passes and one permissions warning for privileged Nginx syntax validation. Field dry-run yielded 19 passes and the same warning. These tools checked the running state and did not catch the failed boot unit.
- Three JavaScript state tests passed on the Mac. Source-only network verification returned 15 passes, one warning for absent Linux `systemd-analyze`, and zero failures. The full Python suite was not rerun. Production services and capture controls were left alone.

See [architecture](architecture.md), [field decisions](field-readiness.md), and [development plan](../maine-field-release.md#development-and-deployment).
