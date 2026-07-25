#!/bin/sh
set -eu

AP_CONNECTION="cameraQ-Hotspot"
AP_SSID="cameraQ"
AP_PASSWORD="cameraQ123"
AP_HOSTNAME="cameraq"
AP_CHANNEL="6"
ACTIVATE=0
INSTALL_PACKAGES=1
ROLLBACK_CONNECTION=""
ROLLBACK_MINUTES="60"
PROJECT_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd -P)
DEPLOY_DIR="$PROJECT_ROOT/deploy/standalone-ap"

usage() {
    cat <<'EOF'
Usage: sudo ./scripts/provision-standalone-ap.sh [OPTIONS]

Prepare an idempotent cameraQ standalone Wi-Fi access point configuration.
The access point is not activated unless --activate is supplied.

Options:
  --ssid SSID                  Wi-Fi network name (default: cameraQ)
  --password PASSWORD          WPA2 passphrase, 8-63 characters
  --hostname HOSTNAME          mDNS hostname without .local (default: cameraq)
  --channel CHANNEL            2.4 GHz channel 1-11 (default: 6)
  --activate                   Activate the AP after provisioning
  --rollback-connection NAME   Arm rollback to an existing Wi-Fi profile
  --rollback-minutes MINUTES   Rollback delay (default: 60)
  --skip-packages              Do not run apt update/install
  -h, --help                   Show this help text
EOF
}

fail() {
    printf 'cameraQ AP provisioning failed: %s\n' "$*" >&2
    exit 1
}

require_value() {
    [ "$#" -ge 2 ] || fail "$1 requires a value"
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --ssid)
            require_value "$@"
            AP_SSID=$2
            shift 2
            ;;
        --password)
            require_value "$@"
            AP_PASSWORD=$2
            shift 2
            ;;
        --hostname)
            require_value "$@"
            AP_HOSTNAME=$2
            shift 2
            ;;
        --channel)
            require_value "$@"
            AP_CHANNEL=$2
            shift 2
            ;;
        --activate)
            ACTIVATE=1
            shift
            ;;
        --rollback-connection)
            require_value "$@"
            ROLLBACK_CONNECTION=$2
            shift 2
            ;;
        --rollback-minutes)
            require_value "$@"
            ROLLBACK_MINUTES=$2
            shift 2
            ;;
        --skip-packages)
            INSTALL_PACKAGES=0
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            fail "unknown option: $1"
            ;;
    esac
done

[ "$(id -u)" -eq 0 ] || fail "run this script as root (use sudo)"
[ -n "$AP_SSID" ] || fail "SSID cannot be empty"
case "$AP_SSID$AP_PASSWORD$AP_HOSTNAME" in
    *'
'*) fail "SSID, password, and hostname must not contain newlines" ;;
esac
PASSWORD_LENGTH=${#AP_PASSWORD}
[ "$PASSWORD_LENGTH" -ge 8 ] && [ "$PASSWORD_LENGTH" -le 63 ] || \
    fail "WPA2 password must contain 8-63 characters"
case "$AP_HOSTNAME" in
    *[!A-Za-z0-9-]*|'') fail "hostname may contain only letters, numbers, and dashes" ;;
esac
case "$AP_CHANNEL" in
    1|2|3|4|5|6|7|8|9|10|11) ;;
    *) fail "2.4 GHz channel must be between 1 and 11" ;;
esac
case "$ROLLBACK_MINUTES" in
    ''|*[!0-9]*) fail "rollback minutes must be a positive integer" ;;
esac
[ "$ROLLBACK_MINUTES" -gt 0 ] || fail "rollback minutes must be positive"
[ -z "$ROLLBACK_CONNECTION" ] || [ "$ACTIVATE" -eq 1 ] || \
    fail "--rollback-connection requires --activate"

for FILE_NAME in cameraq-dhcp.service 90-cameraq-dhcp dnsmasq-hotspot.conf \
    cameraq.nginx.conf cameraq-http.service cameraq-hotspot-rollback; do
    [ -f "$DEPLOY_DIR/$FILE_NAME" ] || fail "missing deployment asset: $FILE_NAME"
done

if [ "$INSTALL_PACKAGES" -eq 1 ]; then
    apt-get update
    DEBIAN_FRONTEND=noninteractive apt-get install -y \
        network-manager dnsmasq-base avahi-daemon nginx-light
fi

for COMMAND_NAME in nmcli systemctl systemd-run dnsmasq nginx hostnamectl; do
    command -v "$COMMAND_NAME" >/dev/null 2>&1 || fail "required command not found: $COMMAND_NAME"
done

if [ -n "$ROLLBACK_CONNECTION" ]; then
    nmcli -t -f NAME connection show | grep -Fqx "$ROLLBACK_CONNECTION" || \
        fail "rollback profile does not exist: $ROLLBACK_CONNECTION"
fi

BACKUP_STAMP=$(date -u +%Y%m%dT%H%M%SZ)
BACKUP_DIR="/var/backups/cameraq-standalone-ap/$BACKUP_STAMP"
mkdir -p "$BACKUP_DIR"

backup_path() {
    SOURCE_PATH=$1
    if [ -e "$SOURCE_PATH" ] || [ -L "$SOURCE_PATH" ]; then
        RELATIVE_PATH=${SOURCE_PATH#/}
        mkdir -p "$BACKUP_DIR/$(dirname -- "$RELATIVE_PATH")"
        cp -a "$SOURCE_PATH" "$BACKUP_DIR/$RELATIVE_PATH"
    fi
}

backup_path /etc/hostname
backup_path /etc/NetworkManager/system-connections/cameraQ-Hotspot.nmconnection
backup_path /etc/systemd/system/cameraq-dhcp.service
backup_path /etc/NetworkManager/dispatcher.d/90-cameraq-dhcp
backup_path /etc/cameraq/dnsmasq-hotspot.conf
backup_path /etc/nginx/sites-available/cameraq
backup_path /etc/nginx/sites-enabled/cameraq
backup_path /etc/nginx/sites-enabled/default
backup_path /etc/avahi/services/cameraq-http.service
backup_path /usr/local/sbin/cameraq-hotspot-rollback

install -d -o root -g root -m 0755 /etc/cameraq
install -d -o root -g root -m 0755 /etc/NetworkManager/dispatcher.d
install -d -o root -g root -m 0755 /etc/nginx/sites-available /etc/nginx/sites-enabled
install -d -o root -g root -m 0755 /etc/avahi/services
install -o root -g root -m 0644 "$DEPLOY_DIR/cameraq-dhcp.service" \
    /etc/systemd/system/cameraq-dhcp.service
install -o root -g root -m 0755 "$DEPLOY_DIR/90-cameraq-dhcp" \
    /etc/NetworkManager/dispatcher.d/90-cameraq-dhcp
install -o root -g root -m 0644 "$DEPLOY_DIR/dnsmasq-hotspot.conf" \
    /etc/cameraq/dnsmasq-hotspot.conf
install -o root -g root -m 0644 "$DEPLOY_DIR/cameraq.nginx.conf" \
    /etc/nginx/sites-available/cameraq
install -o root -g root -m 0644 "$DEPLOY_DIR/cameraq-http.service" \
    /etc/avahi/services/cameraq-http.service
install -o root -g root -m 0755 "$DEPLOY_DIR/cameraq-hotspot-rollback" \
    /usr/local/sbin/cameraq-hotspot-rollback
ln -sfn /etc/nginx/sites-available/cameraq /etc/nginx/sites-enabled/cameraq
if [ -L /etc/nginx/sites-enabled/default ]; then
    rm -f /etc/nginx/sites-enabled/default
fi

hostnamectl set-hostname "$AP_HOSTNAME"

if nmcli -t -f NAME connection show | grep -Fqx "$AP_CONNECTION"; then
    printf 'Updating existing NetworkManager profile %s.\n' "$AP_CONNECTION"
else
    nmcli connection add type wifi ifname wlan0 con-name "$AP_CONNECTION" \
        ssid "$AP_SSID"
fi

nmcli connection modify "$AP_CONNECTION" \
    connection.interface-name wlan0 \
    connection.autoconnect yes \
    connection.autoconnect-priority 100 \
    connection.autoconnect-retries 0 \
    802-11-wireless.mode ap \
    802-11-wireless.band bg \
    802-11-wireless.channel "$AP_CHANNEL" \
    802-11-wireless.ssid "$AP_SSID" \
    802-11-wireless.hidden no \
    802-11-wireless.powersave 2 \
    802-11-wireless-security.key-mgmt wpa-psk \
    802-11-wireless-security.proto rsn \
    802-11-wireless-security.pmf 2 \
    802-11-wireless-security.psk "$AP_PASSWORD" \
    ipv4.method manual \
    ipv4.addresses 10.42.0.1/24 \
    ipv4.gateway "" \
    ipv4.dns "" \
    ipv4.never-default yes \
    ipv6.method disabled

systemctl daemon-reload
dnsmasq --test --conf-file=/etc/cameraq/dnsmasq-hotspot.conf
nginx -t
systemctl enable --now NetworkManager.service
systemctl enable avahi-daemon.service
systemctl enable nginx.service
systemctl restart avahi-daemon.service
systemctl restart nginx.service

ACTIVE_CONNECTION=$(nmcli -g GENERAL.CONNECTION device show wlan0)
if [ "$ACTIVE_CONNECTION" = "$AP_CONNECTION" ]; then
    systemctl restart cameraq-dhcp.service
else
    systemctl stop cameraq-dhcp.service || true
fi

if [ "$ACTIVATE" -eq 1 ]; then
    if [ -n "$ROLLBACK_CONNECTION" ]; then
        systemctl stop cameraq-ap-rollback.timer >/dev/null 2>&1 || true
        systemctl stop cameraq-ap-rollback.service >/dev/null 2>&1 || true
        systemd-run --quiet --collect \
            --unit=cameraq-ap-rollback \
            --on-active="${ROLLBACK_MINUTES}m" \
            --timer-property=AccuracySec=1s \
            --description="Rollback cameraQ hotspot to $ROLLBACK_CONNECTION" \
            /usr/local/sbin/cameraq-hotspot-rollback "$ROLLBACK_CONNECTION"
        printf 'Rollback timer armed for %s minutes.\n' "$ROLLBACK_MINUTES"
    fi
    nmcli connection up "$AP_CONNECTION" ifname wlan0
fi

printf '\ncameraQ standalone AP provisioning is complete.\n'
printf 'SSID: %s\n' "$AP_SSID"
printf 'Address: http://10.42.0.1 and http://%s.local\n' "$AP_HOSTNAME"
printf 'Backup: %s\n' "$BACKUP_DIR"
