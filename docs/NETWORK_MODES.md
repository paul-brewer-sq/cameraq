# cameraQ Network Modes

cameraQ supports two mutually exclusive `wlan0` modes. Development Mode joins a saved
Wi-Fi network with Internet access. Field Mode broadcasts the cameraQ hotspot and does
not require a router or Internet connection. Switching, validation, and rollback run as
systemd services, so losing the initiating SSH connection does not stop them.

## Installed Commands

```bash
cameraq-mode status
cameraq-mode verify
cameraq-mode dev --dry-run
cameraq-mode field --dry-run
sudo cameraq-mode dev
sudo cameraq-mode field
```

The optional `sudo cameraq-dev` and `sudo cameraq-field` aliases perform the same
transitions.

`status`, `verify`, and the two dry-run forms do not activate or modify connections,
restart services, create state files, cancel timers, or acquire a writable transition
lock. `verify` prints PASS/WARN/FAIL results and exits nonzero when a required check
fails. A warning means that a property, such as an inactive access point's runtime
behavior, cannot be proven without performing the real transition.

## Development Mode

The default Development profile is `SpatialQ`. NetworkManager obtains an address,
gateway, and DNS servers using DHCP. cameraQ remains running and Nginx continues to
serve it on port 80, so local clients can normally use `http://cameraq.local` or the
Pi's DHCP address. SSH remains enabled.

Run a read-only preflight first:

```bash
cameraq-mode dev --dry-run
```

Then switch:

```bash
sudo cameraq-mode dev
```

The command prints reconnect guidance before changing `wlan0`. The original SSH
session may disconnect. Join `SpatialQ` on the client and reconnect with one of:

```bash
ssh <user>@cameraq.local
ssh <user>@<development-ip>
```

Development success requires all of the following within the configured timeout:

- `SpatialQ` is the active `wlan0` connection.
- `wlan0` has a non-link-local IPv4 address.
- A default route exists through `wlan0`.
- NetworkManager reports full connectivity.
- DNS resolves both configured test hosts.
- HTTPS reaches both configured test URLs.

The checks do not rely on ICMP ping. By default they validate GitHub and Debian package
infrastructure.

## Field Mode

The default Field profile is `cameraQ-Hotspot`:

```text
SSID:       cameraQ
Password:   cameraQ123
Pi address: 10.42.0.1/24
URLs:       http://cameraq.local and http://10.42.0.1
```

The password remains stored only in NetworkManager. The transition CLI retrieves it
for the success display but never writes it to the transition log, configuration, or
runtime state.

Run a read-only preflight first:

```bash
cameraq-mode field --dry-run
```

Then switch:

```bash
sudo cameraq-mode field
```

The original SSH session may disconnect. Join the `cameraQ` network and reconnect:

```bash
ssh <user>@cameraq.local
```

Field success requires the configured hotspot to be active, `iw` to report AP mode,
`10.42.0.1/24` to be present, dnsmasq to be active on UDP port 67, cameraQ/Nginx/Avahi
to be active, and HTTP to respond locally and at `10.42.0.1`.

## Automatic Rollback

Before a disruptive transition, cameraq-mode writes a root-controlled rollback state
file and uses `systemd-run --on-active` to arm a transient timer. The transition itself
also runs as a systemd service. Both therefore continue if the terminal closes, the
client changes Wi-Fi, or SSH disconnects.

For a failed Development transition, the rollback target is always Field Mode. The
rollback reactivates `cameraQ-Hotspot`, restores `10.42.0.1/24`, starts hotspot DHCP,
and validates the AP and local HTTP service. A failed Field transition attempts to
restore the previously verified Development connection.

On success, the rollback state is removed before the timer is stopped. This ordering,
together with a transition lock, prevents a timer racing with a successful transition.
An old timer that starts late sees no armed state and exits without changing networking.

## Reboot Persistence

After a successful transition, cameraq-mode atomically records `dev` or `field` under
`/var/lib/cameraq-network-mode/desired-mode` and adjusts autoconnect only on the two
configured profiles. `cameraq-network-boot.service` explicitly restores that mode at
boot.

If a saved Development mode cannot be restored at boot, cameraQ safely activates Field
Mode for that boot while retaining `dev` as the desired mode for a future retry. It does
not overwrite or delete the saved Development credentials.

## Status and Logs

```bash
cameraq-mode status
sudo tail -n 100 /var/log/cameraq-network-mode.log
sudo journalctl -u 'cameraq-network-*' -b
sudo journalctl -t cameraq-network-mode -b
```

Status reports the detected mode, active NetworkManager connection, `wlan0` state,
SSID, IPv4 address, default route and gateway, Internet validation, service states,
DHCP state, and expected cameraQ URLs.

Transition logs include timestamps, requested mode, previous connection, actions,
validation failures, rollback status, and final mode. Wi-Fi passwords are excluded.

## Configuration

The installer creates `/etc/cameraq/network-mode.conf` only when it does not already
exist. Rerunning the installer preserves local settings.

To change the Development profile name, edit:

```text
DEV_CONNECTION=SpatialQ
```

The named NetworkManager profile must already exist. The utility never creates a
duplicate or copies its credentials.

To change the Development rollback timeout, edit:

```text
DEV_TIMEOUT_SECONDS=60
```

Timeouts must be between 10 and 600 seconds. Changes apply to the next transition; no
systemd unit regeneration is required. After editing, validate without switching:

```bash
cameraq-mode verify
cameraq-mode dev --dry-run
```

## Provisioning a Future Node

1. Install Raspberry Pi OS/Debian with NetworkManager, SSH, and Avahi.
2. Create or import the saved Development Wi-Fi profile.
3. Provision the existing `cameraQ-Hotspot`, DHCP, Nginx, and Avahi configuration:

   ```bash
   sudo ./scripts/provision-standalone-ap.sh
   ```

   Do not use `--activate` during unattended installation.

4. Preview the network-mode installation without making changes:

   ```bash
   ./deploy/install-network-mode.sh --dry-run
   ```

5. Install the utility and units without switching modes:

   ```bash
   sudo ./deploy/install-network-mode.sh
   ```

6. Run `cameraq-mode verify`, then perform the user-assisted tests below.

The installer validates both profiles and all commands, preserves an existing config,
backs up replaced managed files under `/var/backups/cameraq-network-mode/`, and enables
only the boot restoration service. It never activates a connection.

## Required User-Assisted Tests

Local validation cannot prove that a separate Mac or iPad receives a DHCP lease, retains
the intended no-Internet hotspot, resolves mDNS, or can reconnect over SSH. Do not mark
the network sprint complete until these tests are performed.

### 1. Field to Development

1. Connect a Mac or iPad to `cameraQ` and SSH to `cameraq.local`.
2. Run `sudo cameraq-mode dev` and confirm the SSH session disconnects.
3. Join `SpatialQ`, reconnect, and run `cameraq-mode status`.
4. Verify Internet, DNS, Codex, cameraQ, and SSH.

### 2. Failed Development Transition

Use a deliberately invalid temporary test profile or make `SpatialQ` unavailable. Do
not edit the real `SpatialQ` credentials. From Field Mode, run the Development switch,
wait for the configured timeout, then confirm the `cameraQ` hotspot returns. Verify
cameraQ, SSH, and the rollback log.

### 3. Development to Field

From SSH over `SpatialQ`, run `sudo cameraq-mode field`, join `cameraQ`, and verify both
Field URLs, SSH, Preview, Still Capture, and Timelapse.

### 4. Reboot Persistence

Set each mode in turn, reboot, and verify its connection, cameraQ, SSH, and the expected
Internet behavior after boot.

See [NETWORK_RECOVERY.md](NETWORK_RECOVERY.md) for console recovery and uninstall steps.
