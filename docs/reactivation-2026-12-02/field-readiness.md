# CameraQ Maine field readiness

This archived assessment describes the system before Adaptive Exposure V1 was deployed. See the [Maine release notes](../maine-field-release.md) for the later software and test results.

December 2, 2026 · Planned departure December 3

**Go for supervised captures with a recovery path.** Treat the overnight run as conditional until the actual field power setup, offline cold boot, appliance clock, and a scheduled JPEG-to-download test pass. Current health is a clean idle snapshot. Ethernet access is available in the lab and the hotspot is currently working.

| Readiness area | Evidence and decision |
| --- | --- |
| Battery | Idle power telemetry was clean and input was about 5.13 V. The official PSU replacement was reported. Battery model, output profiles, cable loss, cold runtime, and behavior while encoding are unverified. Keep the official supply as fallback where mains are available. |
| Standalone Wi-Fi and offline use | The AP, AP DHCP lease, and numeric HTTP response were observed. The operator viewed live imagery via standalone Wi-Fi. The local design requires no uplink. Verify a full flow on a field client while lab Ethernet and other uplinks are absent from the field setup. |
| Automatic startup and unexpected power loss | The network boot unit failed this boot. Fallback activated the hotspot and DHCP but failed its Nginx validation just before Nginx started. Saved intent is still `dev`. A running job fails after restart and keeps committed frames. A persisted scheduled job can start when the app returns, including if its start time passed. |
| Overnight operation | The backend supports unattended schedules. Earlier long missions produced thousands of JPEGs and MP4s but overran their requested duration under earlier code. The August build enforces a requested stop deadline and has a bounded camera recovery loop. No new overnight capture was run. |
| Video, Library, and download | Review-video generation is on the Pi. Historical metadata records completed encodes, including two August early-stop runs. Existing original JPEG, thumbnail, MP4 range response, and completed and partial MP4 downloads were verified. Cold field encoding and mobile playback still deserve one short check. |
| Clean shutdown and clock | systemd sends SIGTERM and gives the application 30 seconds. The OS has an RTC node and the sampled clock was synchronized. Confirm the actual clock after cold offline boot. A clean shutdown and subsequent restart were not rerun in this assessment. |
| Thermal and storage | 55–58 °C at low load, older hardware test 82 °C with a soft-temperature event, physical cooling unknown. About 169.3 GiB storage was free. Estimate each job from the intended cadence, recent comparable JPEG sizes and MP4 room. |

## P0 · Resolve before departure

- [ ] **Offline cold start.** With no active capture, arrange a supervised graceful shutdown and start on the intended field setup with Ethernet disconnected. Keep monitor/keyboard available. Join `cameraQ` on the actual field client, obtain a DHCP address, open `http://10.42.0.1`, and confirm Control, camera status, and the Pi clock. Record whether the boot unit reaches success. If cold-start access needs intervention, bring the console and limit use to supervised captures.
- [ ] **Field power.** Check that the planned battery and cable supply an appropriate 5 V USB-C profile for the Pi and attached gear. Pi 5 prefers a 5 V / 5 A profile for full peripheral headroom. Run preview, capture, and encoding on the same battery and cable while watching current and historical flags. Take enough measured runtime or energy for the capture, processing, and reserve. If power is unstable or endurance is unclear, use a proven source or shorten the mission. [Raspberry Pi 5 power guidance](https://www.raspberrypi.com/documentation/computers/raspberry-pi.html#power-supply)
- [ ] **Recovery access.** Confirm the field client has the hotspot credential and a working SSH login, or pack a local console and verify you can log in. Use the numeric field URL. Save the [quick start](quick-start.md) offline.

## P1 · Validate before departure

- [ ] **Short scheduled rehearsal.** On the field client, take a still and check image focus. Schedule a 1–2 minute time-lapse a few minutes ahead using representative manual exposure and a longer interval. Close the browser after scheduling and reconnect to verify autonomous start. Verify JPEGs, actual capture deadline, completed preview, Library playback and downloaded MP4. Run a separate short early-stop trial only if needed.
- [ ] **Cooling and headroom.** Inspect the enclosure and cooler. Check temperature and flags during representative capture and encoding. Plan storage using recent examples. At 30 s cadence, 8 h is approximately 960 frames and 3.1 GB at the historical 3.27 MB median, or 8.6 GB at the historical 8.98 MB maximum, plus video and margin. At 1 s cadence the same 8 h could require about 94 GB at the median or 259 GB at that maximum. The saved 1 s configuration is a short-test default.
- [ ] **Shutdown sequence.** Wait for capture and preview processing, cleanly power off, and verify recovery after restart as part of the supervised cold-start check. Do not simulate abrupt power loss on the only working card before departure.

## P2 · During or after Maine

- [ ] Log enclosure temperature, elapsed battery use, active/latched power flags, exposure, actual frame cadence and missed slots during a supervised trial. Preserve JPEGs, MP4s, and mission records as field evidence. Record whether the desired clock survived a cold offline start.
- [ ] Reproduce the boot-order issue in a controlled setup after the trip, confirm the intended Development profile and rollback behavior, and add a test covering both saved modes without Ethernet.
- [ ] Check a true long exposure and a representative overnight run on the August baseline. Verify graceful Stop during a long exposure, capture deadline, partial video handling, and the quality of downloaded data.

## P3 · Longer-term

- [ ] Add deterministic release identity, a tested backup/restore, and an offline recovery runbook. Move mutable settings outside deployed code.
- [ ] Evaluate battery telemetry, a workload-based storage estimate, thermal alarms, and optional durable completion or resumption policy. Assess additional local astronomy processing after preserving a reliable capture path.
- [ ] Add optional read-only LaunchQ monitoring in the lab. Document access protections and rotate a known default credential in a maintenance window after recovery access is proven.

The controlled cold boot, short field capture, battery swap and unattended run were left pending. Read-only inspection did not change the Pi.
