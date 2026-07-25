# Standalone Wi-Fi Access Point

cameraQ can run as a field appliance without a router or Internet connection. The
Raspberry Pi broadcasts a WPA2 network, provides client addresses over DHCP, publishes
`cameraq.local` through Avahi, and proxies HTTP port 80 to the cameraQ service on port
8080.

## Architecture

- NetworkManager owns `wlan0`, creates the access point, and assigns `10.42.0.1/24`.
- The `cameraQ-Hotspot` profile has higher autoconnect priority than saved client Wi-Fi
  profiles. Existing profiles such as `SpatialQ` remain available for rollback.
- dnsmasq provides DHCP addresses from `10.42.0.10` through `10.42.0.250`. Its DNS
  function is disabled. A NetworkManager dispatcher hook runs DHCP only while the AP
  profile is active.
- Avahi publishes the host as `cameraq.local` and advertises `_http._tcp` on port 80.
- Nginx listens on port 80 and proxies to cameraQ at `127.0.0.1:8080`. Proxy buffering
  is disabled so the MJPEG Live Preview remains a streaming response.
- Ethernet retains its independent NetworkManager DHCP profile and default route.
- Routing, NAT, a captive portal, and Internet sharing are intentionally absent.

## Provision a Node

From the cameraQ checkout:

```bash
sudo ./scripts/provision-standalone-ap.sh
```

This installs dependencies and configuration but does not switch away from the current
network. Review the configuration, then activate it with a timed safety rollback:

```bash
sudo ./scripts/provision-standalone-ap.sh --skip-packages --activate \
  --rollback-connection SpatialQ --rollback-minutes 60
```

After a client successfully loads cameraQ, cancel the rollback timer:

```bash
sudo ./scripts/confirm-standalone-ap.sh
```

The provisioner is safe to rerun. It updates the same NetworkManager profile and files,
uses one Nginx site, and replaces symlinks rather than making duplicates. Each run saves
preexisting managed files under `/var/backups/cameraq-standalone-ap/<UTC timestamp>/`.

## Default Network

```text
SSID:       cameraQ
Password:   cameraQ123
Pi address: 10.42.0.1/24
DHCP pool:  10.42.0.10-10.42.0.250
URLs:       http://cameraq.local and http://10.42.0.1
```

## Change the SSID or Password

Rerun the provisioner with one or both values:

```bash
sudo ./scripts/provision-standalone-ap.sh --skip-packages \
  --ssid NewCameraName --password 'new-password'
sudo nmcli connection up cameraQ-Hotspot ifname wlan0
```

The WPA2 password must contain 8-63 characters. The secret is stored in
NetworkManager's root-readable connection profile.

## Disable or Roll Back

Switch back to the preserved `SpatialQ` profile and prevent AP autoconnect:

```bash
sudo ./scripts/disable-standalone-ap.sh --fallback SpatialQ
```

To disable the hotspot without joining another Wi-Fi network:

```bash
sudo nmcli connection modify cameraQ-Hotspot connection.autoconnect no
sudo nmcli connection down cameraQ-Hotspot
sudo systemctl stop cameraq-dhcp.service
```

To re-enable it:

```bash
sudo nmcli connection modify cameraQ-Hotspot connection.autoconnect yes
sudo nmcli connection up cameraQ-Hotspot ifname wlan0
```

Backups contain the exact files present before each provisioner run. The main managed
paths are listed below. Restore a selected backup with `sudo cp -a`, reload systemd and
NetworkManager, and restart the affected services.

## Installed Configuration

- `/etc/NetworkManager/system-connections/cameraQ-Hotspot.nmconnection`
- `/etc/NetworkManager/dispatcher.d/90-cameraq-dhcp`
- `/etc/systemd/system/cameraq-dhcp.service`
- `/etc/cameraq/dnsmasq-hotspot.conf`
- `/etc/nginx/sites-available/cameraq`
- `/etc/nginx/sites-enabled/cameraq`
- `/etc/avahi/services/cameraq-http.service`
- `/usr/local/sbin/cameraq-hotspot-rollback`

The existing `/etc/systemd/system/cameraq.service` is not changed.

## Diagnostics

```bash
nmcli device status
nmcli connection show --active
ip address show wlan0
sudo systemctl status cameraq-dhcp nginx avahi-daemon cameraq
sudo journalctl -u cameraq-dhcp -u nginx -u avahi-daemon -u cameraq -b
cat /var/lib/misc/cameraq-dnsmasq.leases
curl http://10.42.0.1/
```

If Apple devices report that the Wi-Fi has no Internet connection, that is expected.
Remain connected to operate cameraQ locally.

## Platform Notes

This configuration was developed for Debian 13 Trixie/Raspberry Pi OS using
NetworkManager 1.52. It deliberately does not install `hostapd`, `dhcpcd`, or legacy
`ifupdown` Wi-Fi configuration. Raspberry Pi OS releases that still use `dhcpcd` require
migration to NetworkManager before using this provisioner. Regulatory settings must
permit the configured Wi-Fi channel; channel 6 is valid in the United States and offers
broad 2.4 GHz client compatibility.

