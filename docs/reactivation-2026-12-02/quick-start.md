# CameraQ field quick start

1. Set up the lens, mount and cooling. Use the official Pi supply or a battery and cable tested through capture and encoding.
2. Join **cameraQ** using the credential provided by the operator. Keep the connection when the client reports no internet. Open `http://10.42.0.1/`. On the lab LAN, use `http://cameraq.local/` where mDNS resolves, or the Pi’s Ethernet DHCP address.
3. In **Settings**, check the IMX477, free storage and power status. Verify the Pi’s local clock before scheduling.
4. In **Control**, start preview, frame the scene and take a still to check focus and exposure. Choose **Auto** for experimental adaptive time-lapse or **Fixed** for a specific shutter time. Auto stills use native camera metering. Adaptive time-lapse requires at least a 1 s interval. Provide additional time for readout and saving when choosing a fixed exposure.
5. Set the duration and choose **Now** or **Scheduled**. Confirm that the mission appears in Capture Status. The browser can close while the Pi captures. After finishing, wait for **Generating Preview** to complete, then play and download the review MP4 from **Library**.
6. Finish capture and encoding before shutdown. Use the Pi desktop’s shutdown action or `sudo systemctl poweroff` in an authenticated Pi shell. Wait for the Pi to halt before unplugging it.

**Startup caveat.** At reactivation, the network boot unit attempted Field fallback but checked Nginx before it became active. If the hotspot or web UI stays unavailable after the boot window, use a Pi console or lab Ethernet. Inspect `cameraq-mode status`, `systemctl status cameraq-network-boot.service nginx cameraq --no-pager`, and the [recovery guide](../NETWORK_RECOVERY.md). Use the numeric field address if mDNS is unreliable.

Finish the [field checklist](field-readiness.md) before relying on an unattended overnight run. See the [release notes](../maine-field-release.md) for test scope and [Adaptive Exposure V1](../adaptive-exposure.md) for tuning and telemetry.
