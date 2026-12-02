# CameraQ Maine field release

December 2, 2026 · Experimental Adaptive Exposure V1

The annotated tag `v0.2.0-maine-field` identifies deployed source commit `3b82da1fe9ac1886f6e66f0a9c8fb179c92ce887` on `feature/bootstrap-v0.1`. These release notes and the public reactivation archive are a later, documentation-only commit on the same branch. The application’s existing status API still reports 0.1.0. Use the tag or full commit to identify the field build.

## Reactivation and verified baseline

The reactivation recovered the summer development history, operator commands, and deployed configuration. The original working summer revision is `753e209fdf433a6552ec95d4d82336772c70b3e6` and remains in the branch ancestry. The Mac development checkout tracks the working feature branch. The Pi serves the application, owns the physical camera, stores mission data, and runs FFmpeg locally. Neither the Mac nor internet access is needed for field operation.

The field node is a Raspberry Pi 5 Model B Rev 1.0 with 7.9 GiB usable RAM, Sony IMX477, Raspberry Pi-derived Debian 13.5, Python 3.13.5, Picamera2 0.3.36, libcamera 0.7.1, Nginx 1.26.3, and FFmpeg 7.1.5. It delivers full-resolution 4056 × 3040 JPEGs and 1080p H.264 review MP4s. OS packages, services, and measured hardware state are recorded in the [reactivation baseline](reactivation-2026-12-02/baseline.md).

## Adaptive Exposure V1

The Control page has an **Auto** time-lapse mode and a **Fixed** shutter mode. Auto stills and existing API start requests with exposure zero use native camera metering unless the API caller explicitly opts in to adaptive time-lapse. Capture Status displays the latest measured shutter while adaptive mode is active.

The first frame seeds the controller from native camera exposure metadata. It meters the median of an 80 × 60 grayscale sample, weights the newest reading by 30%, and applies proportional corrections around normalized luminance 0.32. The deadband is 0.25 EV and the maximum correction is ±0.10 EV per frame. The camera reports the minimum shutter time. The maximum is the lower of the camera limit and `(interval − 0.9 s) / 4`, preserving time for capture and sensor settling without changing the interval. An explicit `cameraq exposure SECONDS` or `cameraq exposure auto` takes over on the next frame for the rest of the current job. Per-frame readings and adjustments are in the mission’s `logs/adaptive-exposure.jsonl`. See the [operator and tuning notes](adaptive-exposure.md).

### Verification and limits

- The focused regression suite passed 136 tests with `TZ=UTC`. The initial host-timezone run exposed a seasonal assumption in a pre-existing time-format assertion.
- The real Pi captured a fixed 15 ms still and finished a 31 s adaptive mission at 3 s intervals with 11 frames and zero skipped slots. Actual shutter moved from approximately 50 ms to 44 ms. The current exposure appeared in Control. The MP4 appeared in the Library, downloaded, and decoded. A second short mission verified the CLI override.
- Both exposure adjustment directions were checked with fixtures. A deliberate lighting change on the real node, sunset through darkness, extended battery operation, and high-exposure thermal and cadence performance remain unverified. A running mission cannot resume after power or process loss. Adaptive gain and white balance are outside V1.

## Lab and field access

On the lab LAN, use `http://cameraq.local/` where mDNS resolves, or the Ethernet DHCP address. For SSH use the operator’s existing Pi account and verify the saved host key. In the field, join the appliance’s `cameraQ` Wi-Fi network with the credential provided by the operator. Open `http://10.42.0.1/`. The same numeric address works for SSH with the operator account when the field client is on the hotspot. Ethernet and the hotspot can coexist.

The December boot restore entered Field fallback after the intended Development Wi-Fi profile failed validation. The fallback activated the hotspot and DHCP, then failed its Nginx check just before the proxy became active. The live Field check subsequently passed. Verify cold startup without Ethernet from the actual field client before relying on unattended operation. Keep local console access available, and verify the intended battery and cable through a representative short capture and encode. See the [quick start](reactivation-2026-12-02/quick-start.md) and [field checklist](reactivation-2026-12-02/field-readiness.md).

## Development and deployment

Open a clone of `feature/bootstrap-v0.1` in Codex on the Mac. Use the existing mock backend and local Node state tests for development, and use an isolated temporary project for Python tests that create mission data. Use verified SSH access for the Pi and its systemd service. The December deployment sent a Git bundle from the Mac, verified its ancestry and exact commit on the Pi, and fast-forwarded the Pi’s feature branch. It confirmed that capture and encoding were idle before restarting `cameraq.service`.

For an authorized maintenance window, fetch and inspect the desired release ref on the Pi, or transfer a verified bundle over SSH. Preserve the operator’s edited `config/cameraq.json`, local-only files, and `data/missions/`, which includes media and telemetry. Keep Wi-Fi profiles in NetworkManager and credentials out of Git. Never copy a Mac checkout wholesale over the Pi. Review the patch and confirm it leaves tracked runtime configuration alone. Establish a local Git rollback branch, verify that neither capture nor encoding is active, fast-forward to the requested revision, and restart only `cameraq.service`. Verify the exact Git revision, active units, HTTP, camera worker, and Library. If verification fails, restore the preceding checkpoint.

### Rollback to the summer baseline

Wait for capture and encoding to finish. From the Pi account’s checkout, confirm the current changes are intentional and the checkpoint resolves to `753e209`. Then run the following during an authorized service window.

```sh
cd ~/cameraq
git status --short
git rev-parse codex/pre-adaptive-exposure
git reset --keep codex/pre-adaptive-exposure
sudo systemctl restart cameraq.service
systemctl is-active cameraq.service nginx.service
curl -fsS http://127.0.0.1/api/camera/status
```

The local rollback branch is installed on the field Pi. If a fresh recovery checkout lacks it, recreate it at the full summer commit above. `git reset --keep` refuses conflicting local changes. If it refuses, inspect those changes and back them up before any further action. Rollback is local to the Pi.

## Public reactivation archive

- [System assessment](reactivation-2026-12-02/system-assessment.md)
- [Deployment baseline](reactivation-2026-12-02/baseline.md)
- [Architecture and network diagrams](reactivation-2026-12-02/architecture.md)
- [Field quick start](reactivation-2026-12-02/quick-start.md)
- [Maine field checklist](reactivation-2026-12-02/field-readiness.md)

The archive describes observations from before the adaptive build. Site identifiers and workstation paths were omitted from the public copies.
