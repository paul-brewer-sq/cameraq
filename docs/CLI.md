# cameraQ Appliance CLI

The `cameraq` command is the operator interface for the imaging appliance. It presents
cameraQ concepts and keeps Linux implementation commands out of routine operation.

## Install

From the cameraQ checkout:

```bash
./scripts/install-cli.sh
```

This installs `/usr/local/bin/cameraq`, pointing it at the current checkout. The Python
package also publishes the `cameraq.cli.main:main` console entry point for packaged
installations. Neither path changes `python3 -m cameraq`, `run-cameraq.sh`, or the
systemd application service.

The checkout launcher starts Python in isolated mode and inserts only the absolute
`src` directory recorded at installation. The caller's working directory, inherited
`PYTHONPATH`, and user site-packages cannot shadow cameraQ with an unrelated
`cameraq.py` file or `cameraq/` directory.

## Command Reference

```text
cameraq status
    Show appliance health.

cameraq exposure
    Show the active mission exposure.

cameraq exposure auto
    Use automatic exposure beginning with the next frame.

cameraq exposure SECONDS
    Use a positive manual exposure beginning with the next frame.

cameraq wifi cameraq
    Switch to standalone cameraQ field mode.

cameraq wifi spatialq
    Switch to the SpatialQ development network.

cameraq wifi status
    Show current network status.

cameraq restart
    Restart cameraQ and verify readiness.

cameraq logs
    Show the last 50 log lines.

cameraq logs -n N
    Show the last N log lines.

cameraq logs -f
    Follow live logs.

cameraq git update
    Update the local repository with a fast-forward pull.

cameraq cli
    Show this command reference.
```

Run `cameraq cli` to generate this reference from the same registry that builds normal
argparse help. `cameraq --help` and command-specific forms such as
`cameraq logs --help` remain available.

## Health and Exit Status

`cameraq status` reports the version and Git commit when available, hostname, uptime,
service and camera state, backend, storage, memory, CPU temperature, power/throttling,
mission state, Wi-Fi mode, Internet connectivity, and the appropriate browser URL.

A nonzero result indicates a true operational failure such as an inactive application
service, unavailable camera, critically low storage, active power/throttling trouble,
an inconsistent Wi-Fi mode, or lost Internet in SpatialQ development mode. No Internet
route is expected in standalone cameraQ field mode and does not make the appliance
unhealthy.

## Live Mission Exposure

`cameraq exposure` reports the current mutable exposure for a running time-lapse.
`cameraq exposure auto` selects automatic exposure, while a positive numeric argument
selects manual exposure in seconds:

```bash
cameraq exposure auto
cameraq exposure 5
cameraq exposure 10
```

The command changes neither the scheduler nor mission identity. A frame already inside
the camera operation finishes with its original exposure. The capture loop reads and
applies the latest value immediately before the next frame. The mission folder, frame
sequence, interval, duration, and capture thread remain unchanged.

Every effective change updates the current exposure and append-only `exposure_changes`
mission metadata, and writes an application/mission log event containing the old value,
new value, originating CLI command, and mission ID. Repeating the already-current value
is a no-op. A scheduled, stopping, completed, or absent mission reports `No active
mission` and is not modified.

## Wi-Fi Switching

The appliance CLI does not contain NetworkManager transition logic. It delegates:

```text
cameraq wifi cameraq  -> cameraq-mode field --dry-run, then sudo cameraq-mode field
cameraq wifi spatialq -> cameraq-mode dev --dry-run, then sudo cameraq-mode dev
cameraq wifi status   -> cameraq-mode status plus read-only appliance details
```

Reconnect instructions are printed before the real transition because the SSH session
normally disconnects. The dry-run and real transition exit codes are preserved.
Automatic rollback, transition locking, validation timeouts, and reboot persistence
remain entirely owned by `cameraq-mode`.

Field reconnect details:

```text
SSID: cameraQ
Password: cameraQ123
URL: http://10.42.0.1
```

SpatialQ reconnect details:

```text
ssh pbrewer@cameraq.local
URL: http://cameraq.local
```

If SpatialQ validation fails, the existing rollback service restores the cameraQ
hotspot after approximately 60 seconds.

## Service, Logs, and Updates

`cameraq restart` elevates only the `systemctl restart` operation. It waits for
`cameraq.service` to become active and then verifies the local application API before
reporting success.

`cameraq logs` reads `cameraq.service` from the system journal. It shows 50 lines by
default, accepts `-n N`, and follows new entries with `-f`.

`cameraq git update` determines the repository from the launcher, service working
directory, or source checkout; it does not depend on the shell's current directory.
The command refuses tracked changes, runs `git fetch` and `git pull --ff-only`, reports
the old and new commits, and deliberately does not restart or install dependencies.

## Advanced and Recovery Commands

The lower-level network command remains installed and supported as the authoritative
implementation and recovery interface:

```bash
cameraq-mode status
cameraq-mode verify
cameraq-mode dev --dry-run
cameraq-mode field --dry-run
sudo cameraq-mode dev
sudo cameraq-mode field
```

See [Network Modes](NETWORK_MODES.md) and [Network Recovery](NETWORK_RECOVERY.md) before
using lower-level NetworkManager, systemd, or recovery procedures.

## Adding a Future Command

Each leaf command supplies one `CommandSpec`: command path, one-line description,
handler, help text, privilege requirement, category, optional argparse configurator,
and optional reference variants. `cameraq cli` and argparse consume that registry.
New command families can add group metadata without modifying existing handlers.
