# cameraQ Network Recovery

Normal switching is remote and does not require a monitor or keyboard. This document is
for diagnosing an automatic rollback or recovering from the Pi console when neither
configured network is reachable.

## Inspect Before Changing Anything

```bash
cameraq-mode status
cameraq-mode verify
nmcli device status
nmcli connection show --active
sudo systemctl status \
  cameraq-network-transition@dev.service \
  cameraq-network-transition@field.service \
  cameraq-network-rollback.service \
  cameraq-network-rollback-trigger.timer
sudo tail -n 200 /var/log/cameraq-network-mode.log
sudo journalctl -u 'cameraq-network-*' -b --no-pager
```

An active rollback timer is expected only during a transition. `cameraq-mode verify`
reports unexpected legacy or current timers as a failure and provides the unit name.

Runtime files are under `/run/cameraq-network-mode/`. They contain mode names,
timestamps, validation results, and a transition token only; they contain no Wi-Fi
passwords. Persistent desired mode is stored in
`/var/lib/cameraq-network-mode/desired-mode`.

## Cancel a Confirmed Stale Transition

Only do this after confirming that no transition or rollback process is active:

```bash
sudo systemctl stop cameraq-network-rollback-trigger.timer
sudo systemctl stop cameraq-network-rollback-trigger.service
sudo systemctl stop cameraq-network-rollback.service
sudo rm -f /run/cameraq-network-mode/transition.state
sudo rm -f /run/cameraq-network-mode/rollback.state
```

Do not cancel an armed timer merely because SSH disconnected; that timer is what makes
the remote Development switch safe.

## Restore Field Mode Manually

From the Pi console:

```bash
sudo nmcli connection down SpatialQ
sudo nmcli connection modify SpatialQ connection.autoconnect no
sudo nmcli connection modify cameraQ-Hotspot connection.autoconnect yes
sudo nmcli connection up cameraQ-Hotspot ifname wlan0
sudo systemctl start cameraq-dhcp.service
```

Validate:

```bash
nmcli -g GENERAL.CONNECTION device show wlan0
iw dev wlan0 info
ip -4 address show dev wlan0
sudo systemctl status cameraq-dhcp nginx avahi-daemon cameraq --no-pager
curl --fail http://10.42.0.1/
```

The connection must be `cameraQ-Hotspot`, `iw` must show `type AP`, and the address must
include `10.42.0.1/24`. Reconnect a client to `cameraQ`, browse to
`http://10.42.0.1`, and SSH to `<user>@cameraq.local`.

After manual recovery, use the normal command once installed so reboot persistence is
recorded consistently:

```bash
sudo cameraq-mode field
```

## Restore Development Mode Manually

From the Pi console:

```bash
sudo systemctl stop cameraq-dhcp.service
sudo nmcli connection down cameraQ-Hotspot
sudo nmcli connection modify cameraQ-Hotspot connection.autoconnect no
sudo nmcli connection modify SpatialQ connection.autoconnect yes
sudo nmcli connection up SpatialQ ifname wlan0
```

Validate:

```bash
nmcli -g GENERAL.CONNECTION,IP4.ADDRESS,IP4.GATEWAY,IP4.DNS device show wlan0
ip -4 route show default dev wlan0
getent ahostsv4 github.com
curl --fail --max-time 10 https://github.com/ -o /dev/null
curl --fail --max-time 10 https://deb.debian.org/ -o /dev/null
```

Then use `sudo cameraq-mode dev` to record the desired mode consistently.

## Repair Service Components

These commands do not alter NetworkManager profiles:

```bash
sudo dnsmasq --test --conf-file=/etc/cameraq/dnsmasq-hotspot.conf
sudo nginx -t
sudo systemctl status cameraq nginx avahi-daemon cameraq-dhcp --no-pager
sudo journalctl -u cameraq -u nginx -u avahi-daemon -u cameraq-dhcp -b
```

Restore installer-managed files by rerunning:

```bash
sudo ./deploy/install-network-mode.sh
```

The installer preserves `/etc/cameraq/network-mode.conf` and creates a timestamped
backup before replacing utility-managed files. Existing backups are under:

```text
/var/backups/cameraq-network-mode/<UTC timestamp>/
```

The earlier hotspot provisioner keeps its own backups under
`/var/backups/cameraq-standalone-ap/`.

## Change a Broken Configuration

Edit `/etc/cameraq/network-mode.conf` from the console, then validate it without changing
the network:

```bash
cameraq-mode verify
cameraq-mode dev --dry-run
cameraq-mode field --dry-run
```

Do not put Wi-Fi passwords in this file. Repair passwords through NetworkManager, for
example with `nmcli connection edit`, so credentials remain in the root-readable
NetworkManager profile.

## Uninstall

Uninstall only when no transition is active:

```bash
sudo ./deploy/install-network-mode.sh --uninstall
```

Uninstall removes the CLI, aliases, installed documentation, logrotate file, and its
three installed systemd units. It does not delete or modify:

- `SpatialQ` or `cameraQ-Hotspot`
- `/etc/cameraq/network-mode.conf`
- `/var/log/cameraq-network-mode.log`
- `/var/lib/cameraq-network-mode/desired-mode`
- installer backups
- cameraQ, Nginx, Avahi, DHCP, or SSH configuration

After uninstall, NetworkManager continues using the profiles' last autoconnect settings.
If necessary, select the desired profile manually with `nmcli connection up`.
